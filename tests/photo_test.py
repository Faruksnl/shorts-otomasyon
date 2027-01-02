"""Gerçek fotoğraf bulma testi (GitHub'da çalışır)."""
import random
from pathlib import Path
from src import visuals

c = visuals.Commons(random.Random(1))
out = Path("work/phototest"); out.mkdir(parents=True, exist_ok=True)
for i, q in enumerate(["Kenan Yıldız", "Miroslav Klose", "Rogério Ceni", "Sergio Agüero",
                       "Anis Hadj Moussa", "Santiago Bernabéu Stadium", "Rams Park"]):
    try:
        kind, p = c.fetch(q, out / f"p{i}")
        print("OK  ", q, "->", p.stat().st_size, "bytes |", visuals.CREDITS[-1])
    except Exception as e:  # noqa: BLE001
        print("FAIL", q, "->", e)
