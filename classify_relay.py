#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import onnxruntime as ort, numpy as np, cv2, json, glob, os
from tokenizers import Tokenizer
tok=Tokenizer.from_file('models/clip/tokenizer.json'); tok.enable_truncation(77); tok.enable_padding(length=77)
vs=ort.InferenceSession('models/clip/vision_model_quantized.onnx',providers=['CPUExecutionProvider'])
ts=ort.InferenceSession('models/clip/text_model_quantized.onnx',providers=['CPUExecutionProvider'])
KEEP=['anime illustration of a beautiful girl','anime girl artwork','photo of a beautiful woman','cosplay photo of a beautiful woman','video game screenshot of an anime girl']
DROP=['screenshot of a chat conversation with text','screenshot of a text document','meme image with text','screenshot of a web page with text','screenshot of a software user interface with menus and buttons']
P=KEEP+DROP; ids=np.array([tok.encode(p).ids for p in P],dtype=np.int64)
te=ts.run(None,{'input_ids':ids})[0]; te/=np.linalg.norm(te,axis=1,keepdims=True)
mean=np.array([0.48145466,0.4578275,0.40821073],dtype=np.float32); std=np.array([0.26862954,0.26130258,0.27577711],dtype=np.float32)
anime=cv2.CascadeClassifier('models/lbpcascade_animeface.xml'); human=cv2.CascadeClassifier(cv2.data.haarcascades+'haarcascade_frontalface_default.xml')
def clip(p):
    im=cv2.imread(p)
    if im is None: return None
    if im.ndim==2: im=cv2.cvtColor(im,cv2.COLOR_GRAY2BGR)
    h,w=im.shape[:2]; s=224/min(h,w); im=cv2.resize(im,(max(224,int(w*s)),max(224,int(h*s))))
    h,w=im.shape[:2]; im=im[(h-224)//2:(h-224)//2+224,(w-224)//2:(w-224)//2+224]
    im=cv2.cvtColor(im,cv2.COLOR_BGR2RGB).astype(np.float32)/255; im=((im-mean)/std).astype(np.float32); im=np.transpose(im,(2,0,1))[None]
    e=vs.run(None,{'pixel_values':im})[0][0]; e/=np.linalg.norm(e)
    sim=e@te.T*100; ex=np.exp(sim-sim.max()); return ex/ex.sum()
def faces(p):
    im=cv2.imread(p)
    if im is None: return 0
    h,w=im.shape[:2]; s=min(1.0,1600/max(h,w))
    if s<1: im=cv2.resize(im,(int(w*s),int(h*s)))
    g=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
    return len(anime.detectMultiScale(g,1.08,6,minSize=(24,24)))+len(human.detectMultiScale(g,1.08,6,minSize=(24,24)))
rows=[]
for f in sorted(glob.glob(r'out\relay_1126407594\records\*\record.json')):
    r=json.load(open(f,encoding='utf-8')); base=os.path.dirname(f); imgs=[]; texts=0; chars=0
    for n in r['nodes']:
        for s in n.get('message') or []:
            if s.get('type')=='image':
                lp=(s.get('data') or {}).get('local_path'); p=os.path.join(base,lp) if lp else None
                if p and os.path.exists(p): imgs.append(p)
            elif s.get('type')=='text': texts+=1; chars+=len((s.get('data') or {}).get('text',''))
    kt=False; fa=False; mk=0
    for p in imgs[:8]:
        pr=clip(p)
        if pr is not None:
            mk=max(mk,float(pr[:len(KEEP)].sum()))
            if int(np.argmax(pr))<len(KEEP): kt=True
        if faces(p)>0: fa=True
    keep=kt or (fa and mk>=0.25)
    rows.append({'card':r['card']['message_id'],'imgs':len(imgs),'texts':texts,'chars':chars,'clip_keep':kt,'face':fa,'max_keep':round(mk,3),'keep':keep})
json.dump(rows,open('out/relay_decisions.json','w',encoding='utf-8'),ensure_ascii=False,indent=1)
for x in rows: print(('KEEP' if x['keep'] else 'DROP'),x)
