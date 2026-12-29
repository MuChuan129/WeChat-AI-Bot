"""All generated pixels and mock requests. No account, real image, or group."""
import base64
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
import warnings
from unittest.mock import Mock, patch

from PIL import Image, PngImagePlugin
import image_input
from image_input import LocalImageError, load_local_image, normalize_jpeg_base64
import plan
from bridge import Blocked, SkipQuestion


def synthetic_jpeg(*, exif=False, size=(16,12), color="red"):
    with Image.new("RGB",size,color) as im, io.BytesIO() as buf:
        props={}
        if exif:
            tags = Image.Exif()
            tags[274]=6
            tags[315]="METADATA-FIXTURE"
            props["exif"]=tags
        im.save(buf,"JPEG",**props)
        return base64.b64encode(buf.getvalue()).decode("ascii")


def stream_answer():
    return io.BytesIO(b'data: {"type":"response.output_text.delta","delta":"red"}\n'
                      b'data: {"type":"response.completed"}\n')


class LocalImageTests(unittest.TestCase):
    def test_png_reencoded_strips_metadata_and_transparency_is_safe(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/"private-fixture.png"
            info=PngImagePlugin.PngInfo()
            info.add_text("description","METADATA-FIXTURE")
            with Image.new("RGBA",(64,32),(255,0,0,0)) as im:
                im.save(p,pnginfo=info)
            encoded=load_local_image(p)
        raw=base64.b64decode(encoded,validate=True)
        self.assertNotIn(b"METADATA-FIXTURE",raw)
        self.assertLessEqual(len(encoded),image_input.MAX_IMAGE_B64)
        with Image.open(io.BytesIO(raw)) as im:
            im.load()
            self.assertEqual((im.format,im.mode,im.size),("JPEG","RGB",(64,32)))
            self.assertTrue(all(value>240 for value in im.getpixel((0,0))))

    def test_jpeg_reencoded_respects_orientation_strips_exif(self):
        encoded=normalize_jpeg_base64(synthetic_jpeg(exif=True))
        raw=base64.b64decode(encoded)
        self.assertNotIn(b"METADATA-FIXTURE",raw)
        with Image.open(io.BytesIO(raw)) as im:
            self.assertEqual(im.size,(12,16))
            self.assertFalse(im.getexif())
            self.assertNotIn("exif",im.info)
            self.assertNotIn("icc_profile",im.info)

    def test_real_decode_required_not_just_magic_bytes(self):
        for encoded in (None,False,"bad",base64.b64encode(b"\xff\xd8\xffsample\xff\xd9").decode(),
                        base64.b64encode(base64.b64decode(synthetic_jpeg())[:-40]+b"\xff\xd9").decode()):
            with self.subTest(encoded_type=type(encoded)), self.assertRaises(LocalImageError):
                normalize_jpeg_base64(encoded)

    def test_file_type_frames_and_bounds(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            names=["wrong.txt","wrong.png","animated.png","large.jpg","missing.jpg"]
            jpeg=base64.b64decode(synthetic_jpeg())
            (root/names[0]).write_bytes(jpeg)
            (root/names[1]).write_bytes(jpeg)
            (root/names[3]).write_bytes(jpeg)
            with Image.new("RGB",(20,20),"red") as first, Image.new("RGB",(20,20),"blue") as second:
                first.save(root/names[2],save_all=True,append_images=[second],duration=100,loop=0)
            for name in names[:3]+names[4:]:
                with self.subTest(name=name), self.assertRaises(LocalImageError) as err:
                    load_local_image(root/name)
                self.assertNotIn(name,str(err.exception))
                self.assertNotIn(str(root),str(err.exception))
            with patch.object(image_input,"MAX_FILE_BYTES",100), self.assertRaises(LocalImageError):
                load_local_image(root/names[3])
            with patch.object(image_input,"MAX_SOURCE_PIXELS",100), self.assertRaises(LocalImageError):
                load_local_image(root/names[3])
            with patch.object(image_input,"MAX_SOURCE_SIDE",10), self.assertRaises(LocalImageError):
                load_local_image(root/names[3])

    def test_large_valid_image_reduced_to_bound(self):
        encoded=normalize_jpeg_base64(synthetic_jpeg(size=(2500,1250)))
        with Image.open(io.BytesIO(base64.b64decode(encoded))) as im:
            self.assertEqual(im.size,(2048,1024))

    def test_local_ask_single_explicit_image_no_history_or_group(self):
        before=Mock()
        log=Mock()
        with patch.object(plan,"credential",return_value="fixture"), \
                patch.object(plan,"request",return_value=stream_answer()) as req:
            result=plan.Plan("fixture").ask_local_image("图里是什么？",threading.Event(),before,log,
                                                        picture=synthetic_jpeg(exif=True))
        self.assertEqual(result,"red")
        req.assert_called_once()
        log.assert_not_called()
        self.assertEqual(before.call_count,2)
        payload=req.call_args.kwargs["payload"]
        self.assertFalse(payload["store"])
        self.assertTrue(payload["stream"])
        self.assertEqual(payload["model"],"fixture")
        self.assertNotIn("tools",payload)
        self.assertNotIn("previous_response_id",payload)
        self.assertNotIn("context",payload)
        self.assertEqual([message["role"] for message in payload["input"]],["user"])
        text, image = payload["input"][0]["content"]
        self.assertEqual(text,{"type":"input_text","text":"图里是什么？"})
        self.assertEqual(image["detail"],"auto")
        raw=base64.b64decode(image["image_url"].split(",",1)[1])
        self.assertNotIn(b"METADATA-FIXTURE",raw)
        self.assertNotIn("微信预览",payload["instructions"])
        self.assertNotIn("群档案",str(payload["input"]))

    def test_local_and_group_corrupt_image_rejected_without_credential_or_request(self):
        for local in (False,True):
            with self.subTest(local=local):
                provider=plan.Plan("fixture")
                method=provider.ask_local_image if local else provider.ask
                before=Mock()
                with patch.object(plan,"credential") as credential, patch.object(plan,"request") as req:
                    with self.assertRaises(LocalImageError):
                        method("看图",threading.Event(),before,Mock(),picture="NOT-A-JPEG")
                    credential.assert_not_called()
                    req.assert_not_called()
                    before.assert_not_called()

    def test_local_cancels_without_request_and_has_no_fallback(self):
        stop=threading.Event()
        provider=plan.Plan("fixture")
        with patch.object(plan,"credential") as credential, patch.object(plan,"request") as req:
            answer=provider.ask_local_image("看看",stop,stop.set,Mock(),picture=synthetic_jpeg())
            self.assertEqual(answer,"")
            credential.assert_not_called()
            req.assert_not_called()

    def test_http_picture_rejection_requires_precise_image_code_and_actual_image(self):
        endpoint=plan.API+"/responses"
        image={"type":"input_image","image_url":"data:image/jpeg;base64,"+synthetic_jpeg(),"detail":"auto"}
        for status,code,has_picture,expected in (
                (400,"invalid_image",True,plan.PictureRejected),
                (413,"image_file_too_large",True,plan.PictureRejected),
                (415,"unsupported_image_media_type",True,plan.PictureRejected),
                (422,"image_parse_error",True,plan.PictureRejected),
                (400,"invalid_image",False,Blocked),
                (400,"invalid_prompt",True,Blocked),
                (422,None,True,Blocked),
                (415,None,True,Blocked),
                (403,"invalid_image",True,Blocked),
                (400,"image_content_policy_violation",True,plan.PicturePolicyRejected),
                (400,"subscription_sharing_unsupported_capability",True,Blocked)):
            with self.subTest(status=status,code=code,has_picture=has_picture):
                response=Mock(status_code=status,content=json.dumps(
                    {"error":{"code":code,"message":"PRIVATE-FIXTURE"}}).encode())
                response.__enter__=Mock(return_value=response)
                response.__exit__=Mock(return_value=False)
                parts=[{"type":"input_text","text":"question"}]+([image] if has_picture else [])
                payload={"model":"fixture","input":[{"role":"user","content":parts}]}
                with patch.object(plan.requests,"request",return_value=response) as req:
                    with self.assertRaises(Blocked) as err:
                        plan.request(endpoint,payload=payload,token="test",stream=True)
                self.assertIs(type(err.exception),expected)
                self.assertNotIn("PRIVATE-FIXTURE",str(err.exception))
                self.assertEqual(req.call_count,1)

    def test_policy_violation_is_not_suggested_as_model_rejection(self):
        event=io.BytesIO(b'data: {"type":"error","code":"image_content_policy_violation"}\n')
        with self.assertRaises(SkipQuestion) as err:
            plan.consume(event,threading.Event(),has_picture=True)
        self.assertIs(type(err.exception),plan.PicturePolicyRejected)
        self.assertNotIsInstance(err.exception,plan.PictureRejected)

    def test_decoder_warning_is_controlled_and_never_echoes_metadata(self):
        def warn(_):
            warnings.warn("SYNTHETIC-PRIVATE-METADATA", UserWarning)
        with warnings.catch_warnings(record=True) as recorded:
            with patch.object(image_input.ImageOps,"exif_transpose",side_effect=warn):
                with self.assertRaises(LocalImageError) as err:
                    normalize_jpeg_base64(synthetic_jpeg())
        self.assertFalse(recorded)
        self.assertNotIn("SYNTHETIC-PRIVATE-METADATA",str(err.exception))


if __name__ == "__main__":
    unittest.main()
