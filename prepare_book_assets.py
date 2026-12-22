"""Prepare a small licensed and original soundtrack library for book production."""
import argparse
import hashlib
import json
import subprocess
import urllib.request
import urllib.parse
from pathlib import Path

import numpy as np
import soundfile as sf

RATE = 24000
RECORDINGS = {
    "forest": ("20090610 0 ambience.ogg", "nille", "Public domain (PDSounds)"),
    "birds": ("Birds forest.ogg", "Barracuda1983", "Public domain"),
    "dog": ("George vuf 1996.ogg", "Broadbeer", "Public domain"),
}


def write(path, audio, level=0.16):
    audio = np.asarray(audio, dtype=np.float32)
    peak = float(np.max(np.abs(audio)))
    if peak:
        audio = audio * (level / peak)
    sf.write(path,audio,RATE)


def filtered_noise(rng, seconds, low, high):
    n = int(seconds*RATE)
    noise = rng.normal(0,1,n)
    freq = np.fft.rfftfreq(n,1/RATE)
    spectrum = np.fft.rfft(noise)
    spectrum *= (freq >= low) * (freq <= high)
    return np.fft.irfft(spectrum,n)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    out=args.out;out.mkdir(parents=True,exist_ok=True)
    rng=np.random.default_rng(42)
    manifest={}
    for name,(filename,author,license_name) in RECORDINGS.items():
        file=filename.replace(" ","_")
        digest=hashlib.md5(file.encode()).hexdigest()
        url=f"https://upload.wikimedia.org/wikipedia/commons/{digest[0]}/{digest[:2]}/{urllib.parse.quote(file)}"
        source="https://commons.wikimedia.org/wiki/File:"+urllib.parse.quote(file)
        try:
            request=urllib.request.Request(url,headers={"User-Agent":"JetsonTTSStudio/1.0 (public domain soundtrack)"})
            data=urllib.request.urlopen(request,timeout=30).read(15*1024*1024)
            temp=out/(name+".ogg");temp.write_bytes(data)
            subprocess.run(["ffmpeg","-v","error","-y","-i",str(temp),"-t","60","-ac","1","-ar",str(RATE),str(out/(name+".wav"))],check=True)
            audio,_=sf.read(out/(name+".wav"),dtype="float32")
            if name=="dog":
                # Repeat the short real bark with small pauses.
                audio=np.concatenate([audio,np.zeros(RATE//4),audio,np.zeros(RATE//5),audio])
            write(out/(name+".wav"),audio,0.25)
            temp.unlink(missing_ok=True)
            manifest[name]={"source":source,"author":author,"license":license_name}
        except Exception as error:
            print(f"{name}: recording unavailable ({error}); creating original substitute")
    # A quiet, original harmonic bed, with plucked phrases and soft sustained tones.
    length=32*RATE;t=np.arange(length)/RATE
    music=np.zeros(length)
    for i,notes in enumerate([(55,60,62),(53,57,60),(50,55,58),(52,55,59)]*2):
        begin=i*4*RATE;n=min(length-begin,4*RATE)
        x=np.arange(n)/RATE
        envelope=np.minimum(1,x*1.6)*np.minimum(1,(4-x)*1.6)
        for note in notes:
            f=440*2**((note-69)/12)
            music[begin:begin+n]+=0.12*envelope*(np.sin(2*np.pi*f*x)+0.15*np.sin(4*np.pi*f*x))
        for j,note in enumerate(notes+[notes[1]+12] if isinstance(notes,list) else (*notes,notes[1]+12)):
            pos=begin+j*RATE;n2=min(length-pos,RATE*2)
            x2=np.arange(n2)/RATE;f=440*2**((note+12-69)/12)
            music[pos:pos+n2]+=0.1*np.sin(2*np.pi*f*x2)*np.minimum(1,x2*80)*np.exp(-x2*3)
    write(out/"music.wav",music,0.32)
    for name,seconds,lo,hi in [("night",22,90,850),("market",18,180,2100),("quiet",12,80,500),
                               ("forest",24,160,2500),("birds",2,1900,4200),("dog",1.3,180,800)]:
        if (out/(name+".wav")).is_file():
            continue
        audio=filtered_noise(rng,seconds,lo,hi)
        if name=="market":
            audio*=0.6+0.4*np.sin(np.arange(len(audio))/RATE*2)**2
        write(out/(name+".wav"),audio,0.13)
        manifest[name]={"source":"Original procedural ambience or effect","license":"Project-generated"}
    for name,seconds,lo,hi,pulses in [("footsteps",2.4,90,1100,5),("rustle",1.4,700,4000,5),
                                     ("splash",1.1,200,3000,3),("clap",1.2,400,4800,4)]:
        audio=filtered_noise(rng,seconds,lo,hi)
        x=np.arange(len(audio))/RATE
        env=sum(np.exp(-np.maximum(0,x-i*seconds/pulses)*18)*(x>=i*seconds/pulses) for i in range(pulses))
        write(out/(name+".wav"),audio*env,0.24)
        manifest[name]={"source":"Original procedural effect","license":"Project-generated"}
    manifest["music"]={"source":"Original procedural instrumental bed","license":"Project-generated"}
    (out/"sources.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(manifest,ensure_ascii=False))


if __name__=="__main__":
    main()
