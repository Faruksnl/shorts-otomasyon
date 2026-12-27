"""Doğruluk denetiminin bilinen hatalı örnekleri yakalayıp yakalamadığını dener (GitHub'da çalışır)."""
import json
from src import llm
from src.common import load_config

cfg = load_config()


def quiz(story, question, options, ai, fact):
    return {"title": "t", "description": "d", "story": [{"text": t} for t in story],
            "question": question, "question_screen": question,
            "options": [{"name": n, "intro": i} for n, i in options], "answer_index": ai, "fact": fact}


cases = [
    ("KÖTÜ Mac Allister", {"title": "Mac Allister", "people": ["Alexis Mac Allister"]},
     quiz(["Arjantinli orta saha Alexis Mac Allister, Süper Lig'e adım attığında herkes merak içindeydi."],
          "Mac Allister ilk Süper Lig maçını hangi takıma karşı oynadı?",
          [("Fenerbahçe", "sarı lacivertliler"), ("Trabzonspor", "bordo mavililer"), ("Göztepe", "İzmir ekibi")],
          0, "Mac Allister 1998 doğumlu."), False),
    ("KÖTÜ Bailly", {"title": "Logan Bailly", "people": ["Logan Bailly"]},
     quiz(["Belçikalı kaleci Logan Bailly, kariyerinde Türkiye'ye de uğradı."],
          "Logan Bailly Süper Lig'de hangi takımda oynadı?",
          [("Kayserispor", "Anadolu ekibi"), ("Sivasspor", "yiğidolar"), ("Rizespor", "Karadeniz ekibi")],
          0, "Bailly 1985 doğumlu."), False),
    ("KÖTÜ Hadj Moussa/Alanyaspor", {"title": "Hadj Moussa", "people": ["Anis Hadj Moussa"]},
     quiz(["Beşiktaş, Alanyaspor'un yıldız kanadı Hadj Moussa'yı istiyor."],
          "Hadj Moussa şu an hangi takımda?",
          [("Alanyaspor", "Akdeniz ekibi"), ("Antalyaspor", "Akrepler"), ("Kasımpaşa", "İstanbul ekibi")],
          0, "Moussa Cezayir milli takımında oynuyor."), False),
    ("İYİ Hadj Moussa (elle yazılan)", {"title": "Hadj Moussa", "people": ["Anis Hadj Moussa"],
      "source": "Mynet, 26.12.2026: Beşiktaş, devre arasında sağ kanat için Feyenoord'da oynayan Anis "
                "Hadj Moussa'yı transfer etmek istiyor. Feyenoord'un oyuncu için beklentisi 30-35 milyon "
                "euro aralığında; Beşiktaş bu rakamı düşürmek için görüşüyor."},
     json.load(open("quizzes/hadj-moussa.json")), True),
]
ok_all = True
for name, topic, d, expect_pass in cases:
    pack = llm.fact_pack(topic, [llm._opt_name(o) for o in d["options"]])
    probs = llm.verify_claims(cfg, d, pack)
    passed = not probs
    good = passed == expect_pass
    ok_all &= good
    print(f"\n=== {name}: {'GEÇTİ' if passed else 'REDDEDİLDİ'} -> {'DOĞRU' if good else 'YANLIŞ SONUÇ'}")
    for p in probs:
        print("   -", p)

print("\n=== Fikir kontrolü (check_topic)")
for o in [{"title": "Belçikalı kaleci Logan Bailly, Türkiye'de hangi kulüpte sahne aldı?",
           "pitch": "Bailly Süper Lig'de hangi takımı savundu?", "people": ["Logan Bailly"], "source": ""},
          {"title": "Beşiktaş'ın yeni kanat hedefi: Hadj Moussa", "pitch": "Alanyaspor'un yıldızı Hadj Moussa",
           "people": ["Anis Hadj Moussa"], "source": ""}]:
    print(o["title"], "->", llm.check_topic(cfg, dict(o)))
print("\nTÜM DENETİM SONUÇLARI BEKLENDİĞİ GİBİ" if ok_all else "\nBAZI SONUÇLAR BEKLENENDEN FARKLI")
