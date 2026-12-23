import numpy as np, wave
sr=44100; T=167; t=np.arange(int(sr*T))/sr
chords=[[220,261.63,329.63],[174.61,220,261.63],[261.63,329.63,392],[196,246.94,293.66]]
out=np.zeros_like(t)
for i in range(int(T//8)+1):
    s,e=i*8,min(T,(i+1)*8)
    idx=(t>=s)&(t<e); tt=t[idx]-s; env=np.minimum(1,tt/2.5)*np.minimum(1,(8-tt)/2.5+0.3)
    ch=chords[i%4]
    pad=sum(np.sin(2*np.pi*f*tt)+0.4*np.sin(2*np.pi*f*2*tt+1) for f in ch)/len(ch)
    sub=np.sin(2*np.pi*ch[0]/2*tt)*0.8
    arp=np.zeros_like(tt)
    for k,n in enumerate(np.arange(0,8,0.5)):
        f=ch[k%3]*2; a=np.exp(-np.clip(tt-n,0,None)*5)*(tt>=n)
        arp+=np.sin(2*np.pi*f*tt)*a*0.18
    out[idx]=(pad*0.5+sub*0.5)*env+arp
out=out/np.abs(out).max()*0.6
st=np.stack([out,np.roll(out,200)],1)
w=wave.open("assets/audio/bed.wav","wb");w.setnchannels(2);w.setsampwidth(2);w.setframerate(sr)
w.writeframes((st*32767).astype("<i2").tobytes());w.close()
