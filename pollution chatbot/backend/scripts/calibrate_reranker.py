"""
Calibrate RERANK_MIN_SCORE for a reranker model, without a Gemini key or real documents.

Run this after changing RERANK_MODEL: every cross-encoder scores on its own scale,
so the "not found" threshold must be measured per model. It indexes a built-in set
of compliance documents (consent order, stack monitoring report, ETP inspection,
show-cause notice, hazardous waste authorisation, a Hindi notice), asks answerable,
near-miss and off-topic questions, and applies the --sweep rule from
eval_retrieval.py: refuse no answerable question, then stop as many others as possible.

Dense search uses a bag-of-words stand-in for Gemini, so only the reranker side of
the gate is measured here; tune RAG_MAX_DISTANCE with eval_retrieval.py --sweep.
Put the result in CALIBRATED_MIN_SCORE (app/rag/reranker.py) or RERANK_MIN_SCORE.

  python -m scripts.calibrate_reranker
  python -m scripts.calibrate_reranker --model BAAI/bge-reranker-v2-m3
"""

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.rag import config  # noqa: E402
from app.rag.chunker import chunk_blocks  # noqa: E402
from app.rag.extract import Block  # noqa: E402
from app.rag.providers import normalise, set_embedder  # noqa: E402
from app.rag.reranker import CrossEncoderReranker, default_model, set_reranker  # noqa: E402
from app.rag.retriever import search  # noqa: E402
from app.rag.store import ChunkStore, set_store, tokenize  # noqa: E402
from scripts.eval_retrieval import is_correct, sweep  # noqa: E402


class BagOfWordsEmbedder:
    """Stand-in for Gemini: hashed word counts, so no API key is needed."""

    name = "calibration:bow:512"

    def _vec(self, text):
        v = np.zeros(512, dtype=np.float32)
        for token in tokenize(text):
            v[int(hashlib.md5(token.encode()).hexdigest(), 16) % 512] += 1.0
        return v

    def embed_documents(self, texts):
        return normalise([self._vec(t) for t in texts])

    def embed_query(self, text):
        return normalise([self._vec(text)])[0]


H, P, T = "heading", "text", "table"

DOCS = {
    ("cto", "indA"): [
        (1, H, "Consent to Operate under the Air Act, 1981"),
        (1, P, "Consent is granted to Raipur Cement Works, Village Mandhar, Raipur, for the manufacture of 2.5 million "
               "tonnes per annum of clinker and 3.2 million tonnes per annum of cement. This consent is valid from "
               "1 April 2025 to 31 March 2030 and must be renewed at least 120 days before it expires."),
        (1, P, "Particulate matter emissions from the kiln stack shall not exceed 30 mg/Nm3. The clinker cooler stack and "
               "the coal mill stack shall each meet a limit of 50 mg/Nm3. Emissions of SO2 from the kiln shall not exceed "
               "100 mg/Nm3 and NOx shall not exceed 600 mg/Nm3."),
        (2, H, "Monitoring and reporting"),
        (2, P, "Stack emissions shall be monitored every quarter by a laboratory accredited by NABL and the results submitted "
               "to the Regional Office within 15 days of sampling. Continuous emission monitoring systems for PM, SO2 and NOx "
               "shall be connected to the Board's online server and kept running at least 90 percent of the time."),
        (2, P, "Petcoke may be used as fuel in the kiln only up to 60 percent of the thermal requirement, with the remainder from "
               "coal or alternative fuels. Fugitive dust at the raw material yard shall be controlled with water sprinkling "
               "and covered conveyors."),
        (3, H, "Water and green belt"),
        (3, P, "Groundwater withdrawal shall not exceed 450 kilolitres per day and is permitted only from the two borewells "
               "listed in the application. A green belt at least 15 metres wide shall be maintained along the plant boundary, "
               "with a minimum of 2,500 trees per hectare."),
    ],
    ("stackq2", "indA"): [
        (1, H, "Stack Monitoring Report, April to June 2025"),
        (1, P, "Sampling at Raipur Cement Works was carried out on 18 June 2025 by EnviroLab Analytics, Bhilai, a NABL accredited "
               "laboratory, following the isokinetic method. All three stacks were operating at normal load during sampling."),
        (1, T, "| Stack | PM (mg/Nm3) | SO2 (mg/Nm3) | NOx (mg/Nm3) |\n| --- | --- | --- | --- |\n"
               "| Kiln | 24.6 | 41 | 412 |\n| Clinker cooler | 38.2 | - | - |\n| Coal mill | 29.4 | - | - |"),
        (2, P, "All measured values were within the limits in the consent to operate. The kiln stack PM value has risen from "
               "19.8 mg/Nm3 in the previous quarter; the laboratory recommends inspecting the bag filter compartments."),
    ],
    ("etp", "indB"): [
        (1, H, "ETP Inspection Note, Bhilai Chemicals Ltd"),
        (1, P, "The effluent treatment plant was inspected on 4 September 2025 by the Regional Officer. The plant consists of "
               "equalisation, chemical dosing, an aeration tank and a secondary clarifier, with a design capacity of 600 m3 per day."),
        (1, T, "| Parameter | Result (mg/l) | Limit (mg/l) |\n| --- | --- | --- |\n| BOD | 42 | 30 |\n| COD | 310 | 250 |\n| TSS | 88 | 100 |"),
        (2, P, "Dried ETP sludge is stored in a covered shed and sent to the common TSDF at Tumgaon for secure landfill. "
               "The flow meter at the ETP outlet was not working at the time of inspection."),
        (2, P, "Directions: repair the outlet flow meter within 7 days, and bring BOD and COD within limits within 30 days by "
               "adding a second aeration stage."),
    ],
    ("scn", "indB"): [
        (1, H, "Show Cause Notice"),
        (1, P, "Treated effluent samples from Bhilai Chemicals Ltd exceeded the consent limits for BOD and COD during the "
               "inspection on 4 September 2025. You are directed to show cause within 15 days of receipt of this notice why "
               "the consent to operate should not be revoked."),
        (1, P, "A personal hearing is fixed for 10 October 2025 at the Regional Office, Bhilai. Environmental compensation of "
               "Rs 4,50,000 is proposed for the period of non-compliance and must be deposited within 30 days if the reply is "
               "not found satisfactory."),
    ],
    ("hwa", "indB"): [
        (1, H, "Hazardous Waste Authorisation"),
        (1, P, "Bhilai Chemicals Ltd is authorised to generate and store the following hazardous wastes: spent catalyst up to "
               "12 tonnes per year, ETP sludge up to 180 tonnes per year, and used oil up to 4 kilolitres per year. Waste may be "
               "stored on site for no more than 90 days."),
        (1, P, "All hazardous waste shall be sent to the common TSDF at Tumgaon with a manifest in Form 10. Used oil shall be "
               "sold only to recyclers registered with the Board. This authorisation is valid until 31 December 2027."),
    ],
    ("hindi", "indA"): [
        (1, H, "सार्वजनिक सूचना"),
        (1, P, "रायपुर सीमेंट वर्क्स को निर्देश दिया जाता है कि भट्ठी की चिमनी से धूल का उत्सर्जन 30 मिलीग्राम प्रति घन मीटर से कम "
               "रखा जाए। कच्चे माल के यार्ड में धूल नियंत्रण के लिए पानी का छिड़काव प्रतिदिन तीन बार किया जाए।"),
    ],
}

A, B = {"industry_id": "indA"}, {"industry_id": "indB"}
GOLDEN = [
    # answerable
    ("What is the particulate matter limit for the kiln stack?", A, "30 mg/Nm3"),
    ("How often do the stacks have to be monitored?", A, "every quarter"),
    ("When does the consent to operate expire?", A, "31 March 2030"),
    ("What PM value was measured at the clinker cooler in the June sampling?", A, "38.2"),
    ("Which laboratory did the stack sampling?", A, "EnviroLab"),
    ("How much petcoke can be used in the kiln?", A, "60 percent"),
    ("What is the groundwater withdrawal limit?", A, "450 kilolitres"),
    ("How wide must the green belt be?", A, "15 metres"),
    ("What was the SO2 at the kiln stack in the last report?", A, "| Kiln | 24.6 | 41"),
    ("चिमनी से धूल का उत्सर्जन कितना होना चाहिए?", A, "30 मिलीग्राम"),
    ("What COD did the ETP inspection find?", B, "| COD | 310"),
    ("Where is the ETP sludge disposed of?", B, "Tumgaon"),
    ("How many days do we have to reply to the show cause notice?", B, "within 15 days"),
    ("How much environmental compensation is proposed?", B, "4,50,000"),
    ("How much spent catalyst are we allowed to store?", B, "12 tonnes"),
    ("When is the personal hearing?", B, "10 October 2025"),
    ("What must be fixed within 7 days?", B, "flow meter"),
    ("Until when is the hazardous waste authorisation valid?", B, "31 December 2027"),
    # near misses: right topic, fact not in the documents
    ("What is the noise limit at the plant boundary at night?", A, None),
    ("What is the mercury emission limit for the kiln?", A, None),
    ("What is the PM limit for the packing plant stack?", A, None),
    ("What penalty was imposed on Raipur Cement Works?", A, None),
    ("What is the BOD limit for our effluent?", A, None),
    ("What is the stack height of the coal mill?", A, None),
    ("When was the last fire safety audit done?", A, None),
    ("What was the PM at the kiln stack in January?", A, None),
    ("What is the SO2 limit for the boiler stack?", B, None),
    ("What is the ammonia level in the groundwater near the plant?", B, None),
    ("Who signed the consent to operate for Bhilai Chemicals?", B, None),
    ("How many tonnes of used oil were sold last year?", B, None),
    # off topic
    ("Who won the football world cup?", A, None),
    ("What is the capital of France?", B, None),
    ("How do I bake sourdough bread?", A, None),
    ("Tell me a joke about engineers.", B, None),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default=None, help="reranker to calibrate (default: the one the service would load)")
    parser.add_argument("--json", type=Path, help="write per-question scores here")
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="replace")  # Hindi on a Windows console
    model = args.model or default_model()
    config.MAX_DISTANCE, config.RERANK_MIN_SCORE = 2.0, 0.0  # gate open; the sweep applies thresholds

    tmp = Path(tempfile.mkdtemp(prefix="rerank_calibration_"))
    try:
        store = ChunkStore(path=tmp, collection_name="calibration", embedder_name=BagOfWordsEmbedder.name)
        set_store(store)
        embedder = BagOfWordsEmbedder()
        set_embedder(embedder)
        for (doc_id, industry), blocks in DOCS.items():
            chunks = chunk_blocks([Block(page=p, text=t, kind=k) for p, k, t in blocks], doc_id=doc_id,
                                  industry_id=industry, region_id="reg1", filename=f"{doc_id}.pdf")
            store.replace_document(doc_id, chunks, embedder.embed_documents([c["text"] for c in chunks]))
        print(f"Indexed {store.count()} chunks. Loading {model} ...", flush=True)
        set_reranker(CrossEncoderReranker(model))

        records, rows, hits, rerank_ms = [], [], 0, []
        for question, scope, contains in GOLDEN:
            result = search(question, scope)
            rerank_ms.append(result.timings_ms["rerank"])
            top = result.top_rerank_score or 0.0
            should, label = False, "refuse"
            if contains is not None:
                rank = next((i for i, c in enumerate(result.chunks, 1) if is_correct(c, {"contains": contains})), None)
                hits += rank is not None
                should, label = (True if rank else None), f"rank={rank}"
            records.append((should, 0.0, top))  # distance left out: the embedder is a stand-in
            rows.append({"question": question, "expect": label, "top_rerank_score": round(top, 4)})
            print(f"{label:<8} top={top:.4f}  {question}", flush=True)
    finally:
        set_store(None)
        shutil.rmtree(tmp, ignore_errors=True)

    _, s, (right, false_answers, false_refusals), table = sweep(records, reranked=True)
    answerable = sum(1 for g in GOLDEN if g[2])
    print(f"\n{model}: answer in the top 5 for {hits}/{answerable}; "
          f"median rerank {sorted(rerank_ms)[len(rerank_ms) // 2]} ms per question")
    print("min_score  right calls  answerable refused  others passed on")
    for score in sorted({key[1] for key in table}):
        r, fa, fr = table[(min(k[0] for k in table), score)]
        print(f"{score:<9}  {r:>4}/{len(records):<6}  {fr:>18}  {fa:>17}")
    print(f"\nRecommended RERANK_MIN_SCORE={s} for {model}: {false_refusals} answerable refused, "
          f"{false_answers} near misses or off-topic questions passed on to the answer model.")
    ans = sorted(r[2] for r in records if r[0])
    neg = sorted(r[2] for r in records if r[0] is False)
    print(f"Lowest answerable top scores {[round(x, 4) for x in ans[:3]]}; "
          f"highest unanswerable {[round(x, 4) for x in neg[-3:]]}")
    if args.json:
        args.json.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
