import base64
import io
import os
import math
import warnings
import runpod
import torch
import numpy as np
from PIL import Image, ImageDraw
from transformers import Sam3Model, Sam3Processor
from rasterio.io import MemoryFile
from rasterio.features import shapes
from rasterio.warp import transform_geom

MODEL = "facebook/sam3"
processor = None
model = None
CONFIG = {
    "bunker": (["sand bunker", "golf sand bunker"], .75),
    "water": (["pond", "golf water hazard"], .50),
    "green": (["golf putting green", "putting green"], .30),
    "tee": (["golf tee box", "rectangular mowed grass"], .30),
    "fairway": (["golf fairway", "strip of closely mowed grass"], .30),
}

def load():
    global model, processor
    if model is None:
        if not torch.cuda.is_available():
            raise RuntimeError("CUDA GPU unavailable")
        token = os.environ.get("HF_TOKEN")
        if not token:
            raise RuntimeError("Configure HF_TOKEN in endpoint secrets")
        p = Sam3Processor.from_pretrained(MODEL, token=token)
        m = Sam3Model.from_pretrained(MODEL, token=token, torch_dtype=torch.float16).to("cuda").eval()
        processor, model = p, m

def detect(image, prompt, threshold):
    inputs = processor(images=image, text=prompt, return_tensors="pt").to("cuda")
    with torch.inference_mode(), torch.autocast("cuda", dtype=torch.float16):
        output = model(**inputs)
    result = processor.post_process_instance_segmentation(output, threshold=threshold, mask_threshold=.5, target_sizes=[(image.height,image.width)])[0]
    for mask, score in zip(result["masks"], result["scores"]):
        yield mask.detach().cpu().numpy().squeeze().astype(bool), float(score.item())

def handler(job):
    data = job.get("input") or {}
    if data.get("action") == "health":
        return {"ok": True, "cuda": torch.cuda.is_available(), "model_loaded": model is not None}
    load()
    if data.get("action") == "smoke":
        image = Image.new("RGB", (640,480), "white")
        draw = ImageDraw.Draw(image)
        draw.ellipse((80,90,250,260), fill="red")
        draw.ellipse((360,170,520,330), fill="red")
        return {"ok": True, "gpu": torch.cuda.get_device_name(0), "detections": [{"score": s} for _,s in detect(image,"red circle",.4)]}
    if data.get("action") != "segment":
        return {"error":"Unknown action"}
    if data.get("rights_confirmed") is not True or not str(data.get("source","")).strip():
        return {"error":"Imagery analysis rights and source required"}
    encoded = data.get("geotiff_base64") or data.get("image_base64")
    if not isinstance(encoded,str) or len(encoded)>7_000_000:
        return {"error":"Provide a supported imagery payload under approximately 5 MB per request"}
    raw = base64.b64decode(encoded, validate=True)
    if not data.get("geotiff_base64"):
        from rasterio.transform import from_bounds
        bounds = data.get("bbox")
        width, height = data.get("width"), data.get("height")
        if not isinstance(bounds,list) or len(bounds)!=4 or not all(isinstance(v,(float,int)) and math.isfinite(v) for v in bounds):
            return {"error":"Invalid WGS84 imagery bounds"}
        west,south,east,north = bounds
        if not (-180<=west<east<=180 and -90<=south<north<=90 and east-west<=0.1 and north-south<=0.1):
            return {"error":"Invalid or oversized imagery bounds"}
        if not isinstance(width,int) or not isinstance(height,int) or not (1<=width<=2048 and 1<=height<=2048):
            return {"error":"Invalid imagery dimensions"}
        with Image.open(io.BytesIO(raw)) as im:
            if im.format not in ("PNG","JPEG") or im.size!=(width,height):
                return {"error":"Imagery provider dimensions or format mismatch"}
            pixels=np.asarray(im.convert("RGB"))
        with MemoryFile() as temp:
            with temp.open(driver="GTiff",width=width,height=height,count=3,dtype="uint8",crs="EPSG:4326",transform=from_bounds(*bounds,width,height)) as out:
                out.write(np.moveaxis(pixels,-1,0))
            raw=temp.read()
    features = []
    with MemoryFile(raw) as mem, mem.open() as ds:
        if ds.driver != "GTiff" or not ds.crs or ds.count<3 or ds.width>2048 or ds.height>2048 or ds.dtypes[:3] != ("uint8",)*3:
            return {"error":"Expected georeferenced RGB uint8 GeoTIFF, maximum 2048 x 2048"}
        for y in range(0,ds.height,768):
            for x in range(0,ds.width,768):
                from rasterio.windows import Window
                win=Window(x,y,min(1024,ds.width-x),min(1024,ds.height-y))
                img=Image.fromarray(np.moveaxis(ds.read([1,2,3],window=win),0,-1))
                affine=ds.window_transform(win)
                accepted={}
                for kind in ["water","bunker","green","tee","fairway"]:
                    prompts,threshold=CONFIG[kind]
                    kept=[]
                    for prompt in prompts:
                        for mask,score in detect(img,prompt,threshold):
                            area=int(mask.sum())
                            if area<12 or (kind=="tee" and area>mask.size*.08):
                                continue
                            if kind in ("bunker","green","tee") and any((mask & m).sum()/area>.25 for m in accepted.get("water",[])):
                                continue
                            if any((mask & m).sum()/max(1,(mask | m).sum())>.55 for m in kept):
                                continue
                            kept.append(mask)
                            for geometry,value in shapes(mask.astype("uint8"),mask=mask,transform=affine):
                                if len(geometry["coordinates"][0])<4:
                                    continue
                                geom=transform_geom(ds.crs,"EPSG:4326",geometry,precision=7)
                                features.append({"type":"Feature","geometry":geom,"properties":{"kind":kind,"confidence":score,"prompt":prompt,"reviewRequired":True}})
                                if len(features)>=1000:
                                    return {"type":"FeatureCollection","features":features,"provenance":{"source":str(data["source"]),"reviewRequired":True,"truncated":True}}
                    accepted[kind]=kept
    return {"type":"FeatureCollection","features":features,"provenance":{"source":str(data["source"]),"reviewRequired":True}}

runpod.serverless.start({"handler":handler})
