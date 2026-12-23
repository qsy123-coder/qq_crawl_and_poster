#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import json, glob, os, sys
import numpy as np, cv2, onnxruntime as ort
from tokenizers import Tokenizer

KEEP = ['anime illustration of a beautiful girl','anime girl artwork','photo of a beautiful woman','cosplay photo of a beautiful woman','video game screenshot of an anime girl']
DROP = ['screenshot of a chat conversation with text','screenshot of a text document','meme image with text','screenshot of a web page with text']
PROMPTS = KEEP + DROP

def magic_ok(p):
    try:
        if not os.path.isfile(p) or os.path.getsize(p) < 4096: return False
        b = open(p,'rb').read(12)
        return b[:3]==bytes.fromhex('ffd8ff') or b[:8]==bytes.fromhex('89504e470d0a1a0a') or b[:6] in (b'GIF87a',b'GIF89a') or (b[:4]==b'RIFF' and b[8:12]==b'WEBP') or b[:2]==b'BM'
    except Exception: return False

def flatten(nodes):
    out=[]
    for n in nodes:
        for s in n.get('message') or []:
            if s.get('type')=='forward':
                ch=(s.get('data') or {}).get('children') or []
                if ch: out.extend(flatten(ch))
            else: out.append({'message':[s]})
    return out

def main():
    root=os.path.dirname(os.path.abspath(__file__))
    model=os.path.join(root,'models','clip')
    tok=Tokenizer.from_file(os.path.join(model,'tokenizer.json')); tok.enable_truncation(77); tok.enable_padding(length=77)
    vs=ort.InferenceSession(os.path.join(model,'vision_model_quantized.onnx'),providers=['CPUExecutionProvider'])
    ts=ort.InferenceSession(os.path.join(model,'text_model_quantized.onnx'),providers=['CPUExecutionProvider'])
    ids=np.array([tok.encode(p).ids for p in PROMPTS],dtype=np.int64)
    te=ts.run(None,{'input_ids':ids})[0]; te/=np.linalg.norm(te,axis=1,keepdims=True)
    mean=np.array([0.48145466,0.4578275,0.40821073],dtype=np.float32); std=np.array([0.26862954,0.26130258,0.27577711],dtype=np.float32)
    anime=cv2.CascadeClassifier(os.path.join(root,'models','lbpcascade_animeface.xml'))
    human=cv2.CascadeClassifier(cv2.data.haarcascades+'haarcascade_frontalface_default.xml')
    def clip(p):
        im=cv2.imread(p)
        if im is None: return None
        if im.ndim==2: im=cv2.cvtColor(im,cv2.COLOR_GRAY2BGR)
        elif im.shape[2]==4: im=cv2.cvtColor(im,cv2.COLOR_BGRA2BGR)
        h,w=im.shape[:2]
        if h<16 or w<16: return None
        s=224/min(h,w); im=cv2.resize(im,(max(224,int(w*s)),max(224,int(h*s))))
        h,w=im.shape[:2]; im=im[(h-224)//2:(h-224)//2+224,(w-224)//2:(w-224)//2+224]
        im=cv2.cvtColor(im,cv2.COLOR_BGR2RGB).astype(np.float32)/255
        im=((im-mean)/std).astype(np.float32); im=np.transpose(im,(2,0,1))[None]
        e=vs.run(None,{'pixel_values':im})[0][0]; e/=np.linalg.norm(e)
        sim=e@te.T*100; ex=np.exp(sim-sim.max()); prob=ex/ex.sum()
        return prob
    def faces(p):
        im=cv2.imread(p)
        if im is None: return 0
        if im.ndim==2: im=cv2.cvtColor(im,cv2.COLOR_GRAY2BGR)
        elif im.shape[2]==4: im=cv2.cvtColor(im,cv2.COLOR_BGRA2BGR)
        h,w=im.shape[:2]; s=min(1.0,1600/max(h,w))
        if s<1: im=cv2.resize(im,(int(w*s),int(h*s)))
        g=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
        return len(anime.detectMultiScale(g,1.08,6,minSize=(24,24)))+len(human.detectMultiScale(g,1.08,6,minSize=(24,24)))
    out=[]
    for f in sorted(glob.glob(os.path.join(root,'out','group_1127523449','records','*','record.json'))):
        r=json.load(open(f,encoding='utf-8')); base=os.path.dirname(f); imgs=[]
        for n in flatten(r['nodes']):
            for s in n['message']:
                if s.get('type')=='image':
                    lp=(s.get('data') or {}).get('local_path'); p=os.path.join(base,lp) if lp else None
                    if p and magic_ok(p): imgs.append(p)
        if not imgs: continue
        clip_top_keep=False; face_any=False; max_keep=0
        for p in imgs[:8]:
            pr=clip(p)
            if pr is not None:
                top=int(np.argmax(pr)); kp=float(pr[:len(KEEP)].sum())
                max_keep=max(max_keep,kp)
                if top < len(KEEP): clip_top_keep=True
            if faces(p)>0: face_any=True
        keep = clip_top_keep or (face_any and max_keep>=0.25)
        out.append({'card_message_id':str(r['card']['message_id']),'images':len(imgs),
                    'clip_top_keep':clip_top_keep,'face':face_any,'max_keep':round(max_keep,3),'keep':keep})
    path=os.path.join(root,'out','clip_decisions.json')
    json.dump(out,open(path,'w',encoding='utf-8'),ensure_ascii=False,indent=1)
    print('records',len(out),'keep',sum(1 for x in out if x['keep']))
    for x in out:
        print(('KEEP' if x['keep'] else 'DROP'),x)

if __name__=='__main__':
    main()
