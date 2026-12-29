"""Build data from official sherpa-onnx Kokoro v1.1 int8 distribution."""
import sys,shutil
from pathlib import Path
if __name__=="__main__":
    src=Path(sys.argv[1])
    dest=Path(__file__).resolve().with_name("voicepack")
    dest.mkdir(exist_ok=True)
    for n in ['LICENSE','README.md','lexicon-zh.txt','lexicon-us-en.txt','model.int8.onnx','tokens.txt','number-zh.fst','date-zh.fst']:
        shutil.copy2(src/n,dest/n)

    shutil.copy2(src/'voices.bin',dest/'voices.bin')
