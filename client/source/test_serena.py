import io,wave,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import voice_local as voice
from serena_client import LocalVoice

class SerenaTest(unittest.TestCase):
    def test_select_and_route(self):
        with tempfile.TemporaryDirectory() as d, patch.object(voice,'_config',Path(d)/'choice'),patch.object(voice,'client') as child:
            try:
                voice.select("Serena")
                self.assertEqual(voice.current(),"Serena")
                voice.listening(print)
                child.start.assert_called_once()
                child.wav.return_value=b'real'
                self.assertEqual(voice.wav('今天怎么样？'),b'real')
                child.wav.assert_called_once_with('今天怎么样？')
                voice.select("清甜自然")
                child.stop.assert_called_once()
                self.assertEqual(voice.current(),"清甜自然")
            finally:voice.stop()
    def test_fallback(self):
        with patch.object(voice.client,'wav',return_value=None):
            with wave.open(io.BytesIO(voice.wav("你好，豆灵。","Serena"))) as w:
                self.assertEqual(w.getframerate(),22050)
    def test_stop_and_missing(self):
        v=LocalVoice()
        with tempfile.TemporaryDirectory() as d, patch('serena_client.LAB',Path(d)):
            v._active=True
            self.assertIsNone(v.wav("你好"))
            self.assertGreater(v._retry,0)
            v.stop()
            self.assertIsNone(v.wav("你好"))

