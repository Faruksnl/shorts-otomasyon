import random
from pathlib import Path
from src import visuals
f = visuals.Footage(random.Random(2), ["beIN SPORTS Türkiye"], ["Haftanın En İyi Golü Süper Lig", "beIN SPORTS Türkiye"])
c = f.candidates() or f.candidates()
print("ADAY SAYISI:", len(c))
for t in c[:15]:
    print(" -", t[0][5:95], "|", t[2], "|", t[3])
out = Path("work/ft"); out.mkdir(parents=True, exist_ok=True)
k, p = f.fetch(out / "clip")
print("İNDİRİLDİ:", p, p.stat().st_size, visuals.CREDITS[-1])
