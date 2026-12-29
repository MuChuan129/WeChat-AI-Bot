"""Build with Windows Python 3.12 x64. Input directory contains the portable exe and notices."""
import msilib as m
from msilib import schema,sequence
from pathlib import Path
import sys
folder=Path(sys.argv[1]).resolve()
db=m.init_database(str(folder/'WeChat-AI-Bot-Setup.msi'),schema,'WeChat AI Bot',m.gen_uuid(),'2.30.0','MuChuan129')
m.add_tables(db,sequence)
m.add_data(db,'Property',[('UpgradeCode','{71AE7DB1-148D-4B20-9791-C991F29B6787}'),('ARPNOMODIFY','1')])
feature=m.Feature(db,'Main','WeChat AI Bot','Windows x64',1)
feature.set_current()
cab=m.CAB('payload')
root=m.Directory(db,cab,None,str(folder),'TARGETDIR','SourceDir')
local=m.Directory(db,cab,root,'','LocalAppDataFolder','.')
desk=m.Directory(db,cab,root,'','DesktopFolder','.')
app=m.Directory(db,cab,local,'','INSTALLDIR','WXAI230|WeChat-AI-Bot')
app.start_component('Bot',feature,0,keyfile='WeChat-AI-Bot.exe')
for name in ('WeChat-AI-Bot.exe','Notices.txt','Install-Serena.cmd','engine.py','relay_serena.py','serena_fast.py'):
    app.add_file(name,str(folder/name))
m.add_data(db,'Shortcut',[('LaunchBot','DesktopFolder','WXAI230|WeChat AI Bot','Bot','[INSTALLDIR]WeChat-AI-Bot.exe',None,'WeChat AI Bot',None,None,None,1,'INSTALLDIR')])
cab.commit(db)
db.Commit()
