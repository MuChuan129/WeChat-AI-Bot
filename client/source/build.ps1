# Offline candidate only. Freeze the approved source into a fresh 2.30-final stage first.
$ErrorActionPreference = 'Stop'
$source = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$stage = Split-Path -Parent $source
if ((Split-Path -Leaf $source) -ne 'source' -or
    (Split-Path -Leaf $stage) -notmatch '^group-relay-2\.30-final-\d{8}T\d{4,6}$') {
    throw 'Build only from the source directory in a new isolated 2.30-final candidate.'
}
foreach($dir in @($source,$stage)){
    if((Get-Item -LiteralPath $dir).Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'No reparse points in build paths'}
}
foreach($n in @('app.py','image_input.py','local_image_panel.py','WeChatLink.cs','QuoteImage.cs','NativeQuoteChecks.cs','GroupRelay.ico')){
    $f=Join-Path $source $n
    if(!(Test-Path -LiteralPath $f -PathType Leaf)){throw ('Missing required source: '+$n)}
    if((Get-Item -LiteralPath $f).Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'No reparse points in source inputs'}
}
foreach($n in @('dist','spec','work','temp','cache','testprofile','home')){
    $p=Join-Path $stage $n
    if(Test-Path -LiteralPath $p){
        if(!(Test-Path -LiteralPath $p -PathType Container) -or ((Get-Item -LiteralPath $p).Attributes -band [IO.FileAttributes]::ReparsePoint) -or @(Get-ChildItem -LiteralPath $p -Force).Count){
            throw ('Build directories must be fresh, empty normal directories: '+$n)
        }
    }else{[void](New-Item -ItemType Directory -Path $p)}
}
foreach($n in @('WeChatLink.exe','NativeQuoteChecks.exe')){
    if(Test-Path -LiteralPath (Join-Path $source $n)){throw ('Refusing to overwrite compiled input: '+$n)}
}
$envs=@('PYTHONDONTWRITEBYTECODE','PYTHONUTF8','TEMP','TMP','LOCALAPPDATA','APPDATA','HOME','USERPROFILE','PYINSTALLER_CONFIG_DIR')
$previous=@{}
foreach($name in $envs){$previous[$name]=[Environment]::GetEnvironmentVariable($name,'Process')}
[void](New-Item -ItemType Directory -Path (Join-Path $stage 'testprofile\local'))
[void](New-Item -ItemType Directory -Path (Join-Path $stage 'testprofile\roaming'))
Push-Location -LiteralPath $source
try {
    $env:PYTHONDONTWRITEBYTECODE='1'
    $env:PYTHONUTF8='1'
    $env:TEMP=Join-Path $stage 'temp'
    $env:TMP=$env:TEMP
    $env:LOCALAPPDATA=Join-Path $stage 'testprofile\local'
    $env:APPDATA=Join-Path $stage 'testprofile\roaming'
    $env:HOME=Join-Path $stage 'home'
    $env:USERPROFILE=$env:HOME
    $env:PYINSTALLER_CONFIG_DIR=Join-Path $stage 'cache'

    # Only check the already-installed local dependencies. Do not download anything.
    python -X utf8 -B -c "import PIL.Image, PIL.ImageTk, PIL._imagingtk, tkinter, PyInstaller; print('Pillow, Tk and PyInstaller are available')"
    if($LASTEXITCODE -ne 0){throw 'Required local dependency missing; do not download automatically'}

    $fw="$env:windir\Microsoft.NET\Framework64\v4.0.30319"
    $common=@('/nologo','/optimize+','/target:exe','/platform:x64',"/reference:$fw\WPF\UIAutomationClient.dll","/reference:$fw\WPF\UIAutomationTypes.dll","/reference:$fw\WPF\WindowsBase.dll",'/reference:System.Web.Extensions.dll','/reference:System.Windows.Forms.dll','/reference:System.Security.dll','/reference:System.Drawing.dll',"/reference:$fw\WPF\System.Speech.dll",'/nowarn:0649' )
    & "$fw\csc.exe" @common /out:WeChatLink.exe WeChatLink.cs QuoteImage.cs Delivery.cs Voice.cs
    if ($LASTEXITCODE -ne 0) { throw 'Native adapter build failed' }
    & "$fw\csc.exe" @common /out:NativeQuoteChecks.exe /main:NativeQuoteChecks WeChatLink.cs QuoteImage.cs Delivery.cs Voice.cs NativeQuoteChecks.cs
    if ($LASTEXITCODE -ne 0) { throw 'Native synthetic-check build failed' }
    & .\NativeQuoteChecks.exe
    if ($LASTEXITCODE -ne 0) { throw 'Native synthetic checks failed' }
    python -X utf8 -B -m unittest -q
    if ($LASTEXITCODE -ne 0) { throw 'Python synthetic tests failed' }

    $icon=(Resolve-Path -LiteralPath 'GroupRelay.ico').Path
    $link=(Resolve-Path -LiteralPath 'WeChatLink.exe').Path
    python -X utf8 -B -m PyInstaller --noconfirm --log-level WARN --onefile --windowed --name GroupRelay --distpath (Join-Path $stage 'dist') --specpath (Join-Path $stage 'spec') --workpath (Join-Path $stage 'work') --icon "$icon" --add-data "$icon;." --add-binary "$link;." --add-data "$source\voicepack;voicepack" --collect-binaries sherpa_onnx --exclude-module pymupdf --exclude-module fitz --exclude-module PIL.ImageQt --exclude-module pandas --exclude-module matplotlib --exclude-module scipy --exclude-module torch --exclude-module cv2 --hidden-import PIL.ImageTk --hidden-import PIL._imagingtk (Resolve-Path -LiteralPath 'app.py').Path
    if ($LASTEXITCODE -ne 0){throw 'Packaging failed'}

    # Verify archive without launching it or importing Group Relay application modules.
    $verify=@"
from pathlib import Path
import hashlib, marshal, types
from PyInstaller.archive.readers import CArchiveReader
source = Path.cwd()
exe = source.parent / 'dist' / 'GroupRelay.exe'
a = CArchiveReader(str(exe))
z = a.open_embedded_archive('PYZ.pyz')
main = marshal.loads(a.extract('app'))
def norm(c):
    return c.replace(co_filename='', co_consts=tuple(norm(v) if isinstance(v, types.CodeType) else v for v in c.co_consts))
modules = ('app', 'plan', 'bridge', 'session', 'demo', 'members', 'memory_window', 'preferences', 'profile_panel', 'profile_memory', 'fallback_panel', 'fallback_provider', 'provider_registry', 'parallel_session', 'parallel_scheduler', 'image_input', 'local_image_panel','studio','research','desktop_jobs','voice_local','serena_client','setup_public')
for n in modules:
    frozen = main if n == 'app' else z.extract(n)
    assert norm(frozen) == norm(compile((source / (n+'.py')).read_bytes(), '', 'exec')), n
helper = next(n for n in a.toc if n.lower().endswith('wechatlink.exe'))
assert a.extract(helper) == (source / 'WeChatLink.exe').read_bytes()
assert a.extract('GroupRelay.ico') == (source / 'GroupRelay.ico').read_bytes()
assert all(n in z.toc for n in ('PIL.Image', 'PIL.ImageTk', 'PIL.JpegImagePlugin', 'PIL.PngImagePlugin'))
native = [n.lower().replace(chr(92), '/') for n in a.toc]
assert any(n.startswith('pil/_imaging.') and n.endswith('.pyd') for n in native), 'Pillow native imaging module missing'
assert any(n.startswith('pil/_imagingtk.') and n.endswith('.pyd') for n in native), 'Pillow Tk module missing'
private = {'login.bin','preferences.bin','members.bin','wechat-account.bin','fallback-settings.json','profile-memory.bin','provider-registry.json','providers.json'}
assert not any(n.startswith('test_') for n in z.toc)
assert not any(n.split('/')[-1] in private for n in native), 'Unexpected private configuration in archive'
def strings(c):
    for v in c.co_consts:
        if isinstance(v, str):
            yield v
        elif isinstance(v, types.CodeType):
            yield from strings(v)
assert any('直连版 2.30' in s for s in strings(main)), 'Visible candidate version missing from app'
print('Frozen source, native adapter, icon, Pillow modules and absence of configs/tests verified.')
print('Candidate SHA256:', hashlib.sha256(exe.read_bytes()).hexdigest())
"@
    $verify | python -X utf8 -B -
    if($LASTEXITCODE -ne 0){throw 'Archive verification failed; do not distribute'}
    $probe=Start-Process -FilePath (Join-Path $stage 'dist\GroupRelay.exe') -WindowStyle Hidden -ArgumentList '--self-test' -PassThru
    if(!$probe.WaitForExit(100000) -or $probe.ExitCode -ne 0){throw 'Bundled document self-test failed'}
    Get-Item -LiteralPath (Join-Path $stage 'dist\GroupRelay.exe') | Select-Object FullName,Length,LastWriteTime
} finally {
    foreach($name in $envs){[Environment]::SetEnvironmentVariable($name,$previous[$name],'Process')}
    Pop-Location
}
