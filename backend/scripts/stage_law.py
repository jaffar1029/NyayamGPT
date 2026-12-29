"""Run from backend: venv/Scripts/python -m scripts.stage_law [fetch|validate|index|check].
No production writes. PDF extraction requires PyMuPDF. Raw snapshots are retained.
"""

import hashlib
import html
import json
import os
import re
from collections import Counter
from pathlib import Path
import sys

import httpx

ROOT = Path(__file__).resolve().parents[1] / "data" / "staging"
BASE = "https://indiacode.gov.in/server/api/"
PDF = "https://www.legislative.gov.in/static/uploads/2025/07/ca7ce5c746fa7480804bbdeb6cb704f0.pdf"
NIA_PDF = BASE + "core/bitstreams/82bf1927-5e52-4aab-a876-50552c5952cd/content"
CRIMINAL = {
    "BNS": "8007a80e-259b-429d-9ca4-1a2f474b5000",
    "BNSS": "73f93470-5f6a-4f0f-bc23-1309e32b9554",
    "BSA": "fa0f7526-d871-41f2-a644-2a42952211f5",
}
ACTS = {
    "BNS": ["AC_CEN_5_23_00048_2023-45_1719292564123", 358, 358],
    "BNSS": ["AC_CEN_5_23_00049_202346_1719552320687", 531, 531],
    "BSA": ["AC_CEN_5_23_00049_2023-47_1719292804654", 170, 170],
    "CPC": ["AC_CEN_3_20_00051_190805_1523340333624", 171, 158],
    "HMA": ["AC_CEN_3_20_00004_195525_1517807318992", 37, 30],
    "IDA": ["AC_CEN_3_20_00033_186904_1523268113865", 64, 62],
    "MVA": ["AC_CEN_30_42_00009_198859_1517807326286", 257, 217],
    "NIA": ["AC_CEN_2_33_00042_00042_1523271998701", 155, 148],
}


def save(name, data):
    (ROOT / name).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8"
    )


def read(name):
    return json.loads((ROOT / name).read_text(encoding="utf8"))


def fetch():
    def search(kind):
        results = []
        for page in range(20):
            response = client.get(
                BASE + "discover/search/objects",
                params={
                    "query": f'dc.identifier.act_id:"{act_id}" AND dc.identifier.collection:{kind}',
                    "size": 100,
                    "page": page,
                },
            )
            data = response.raise_for_status().json()["_embedded"]["searchResult"]
            results.extend(
                o["_embedded"]["indexableObject"] for o in data["_embedded"]["objects"]
            )
            if page + 1 == data["page"]["totalPages"]:
                return results
        raise ValueError("Unexpected pagination")

    with httpx.Client(timeout=90, follow_redirects=True) as client:
        for code, (act_id, _, _) in ACTS.items():
            (act,) = search("ACT")
            save(code + ".raw", [act, search("SECTION")])
        urls = {"COI.pdf": PDF, "NIA.pdf": NIA_PDF}
        urls.update(
            {
                c + ".pdf": BASE + "core/bitstreams/" + uid + "/content"
                for c, uid in CRIMINAL.items()
            }
        )
        for name, url in urls.items():
            data = client.get(url).raise_for_status().content
            if not data.startswith(b"%PDF"):
                raise ValueError(url)
            (ROOT / name).write_bytes(data)


def clean(text):
    text = re.sub(r"<(?:br|hr|/p|/tr|/td)\b[^>]*>", "\n", text, flags=re.I)
    text = html.unescape(re.sub(r"</?[a-zA-Z][^>]*>", "", text))
    return "\n".join(
        " ".join(line.split()) for line in text.splitlines() if line.strip()
    )


def value(item, key):
    return "\n".join(
        x["value"] for x in item["metadata"].get("dc.identifier." + key, [])
    )


def statutes(code):
    act, items = read(code + ".raw")
    act_id, count, last = ACTS[code]
    assert value(act, "act_id") == act_id and len(items) == count
    numbers = {value(x, "section_number") for x in items}
    assert len(numbers) == count and set(map(str, range(1, last + 1))) <= numbers
    if code == "NIA":
        local = {str(x["section"]): x for x in read("../nia.json")}
        save("unmatched_nia.json", [local[n] for n in local.keys() - numbers])
    if code in CRIMINAL:
        import pymupdf

        pages = [p.get_text() for p in pymupdf.open(ROOT / (code + ".pdf"))]
        assert "6th October, 2025" in pages[0]
        text = "\n".join(re.sub(r"^\s*\d+\s*\n", "", p) for p in pages).replace(
            "IndiaCode", ""
        )
        text = re.sub(r"(?m)^ *\d+ *$", "", text)
        pos = text.index("\n1. Short title", text.index("\n1. Short title") + 1)
        starts = {}
        for i in range(1, last + 1):
            pos += re.search(r"(?m)^ *" + str(i) + r"\.\s*", text[pos:]).start()
            starts[i] = pos
    for item in items:
        assert (
            value(item, "act_id") == act_id and value(item, "collection") == "SECTION"
        )
        num = value(item, "section_number")
        title = clean(item["name"])
        body = clean(value(item, "section_page_note"))
        status = "candidate"
        if re.match(r"\W*(omitted|repealed|deleted)", title, re.I):
            status = "historical"
        elif re.search(r"\b(and|or)$", body, re.I) or (code == "BNS" and num == "106"):
            status = "review"
        row = dict(
            law_code=code,
            act_name=act["name"],
            section_number=num,
            section_title=title,
            section_desc=body,
            status=status,
            source_url=BASE + "core/items/" + item["uuid"],
            act_url=BASE + "core/items/" + act["uuid"],
            amendment_notes=clean(value(item, "section_footnote")),
            dates={
                k: v for k, v in act["metadata"].items() if k.startswith("dc.date.")
            },
            history=act["metadata"].get("dc.legislation.history", []),
        )
        if code in CRIMINAL:
            i = int(num)
            section = text[starts[i] : starts.get(i + 1)]
            row["edition"] = "2025-10-06"
            row["pdf_url"] = BASE + "core/bitstreams/" + CRIMINAL[code] + "/content"
            if (code, num) in {("BNS", "72"), ("BNSS", "58")}:
                assert title.rstrip(".") in " ".join(section.split())
                row["section_desc"] = " ".join(section.split("—", 1)[1].split())
                row["source_url"] = row["pdf_url"]
                row["status"] = "candidate"

            def norm(s):
                return re.sub("[^a-z0-9]", "", s.lower())

            row["pdf_match"] = norm(row["section_desc"]) in norm(section)
            if not row["pdf_match"]:
                if (code, num) == ("BNSS", "359"):
                    row["status"] = (
                        "review"  # table layout requires independent checking
                    )
                else:
                    replacement = re.split(r"—|––", section, 1)[1].strip()
                    replacement = re.split(
                        r"\n(?:Of breach of contract|PART II|Character when relevant)",
                        replacement,
                    )[0]
                    assert (
                        replacement.strip().endswith(".")
                        and "IndiaCode" not in replacement
                    )
                    row["section_desc"] = " ".join(replacement.split())
                    row["source_url"] = row["pdf_url"]
                    row["pdf_match"] = norm(row["section_desc"]) in norm(section)
        if code == "NIA":
            old = local.get(num, {}).get("section_desc", "")
            row["local_match"] = " ".join(old.split()) == " ".join(body.split())
            if row["local_match"]:
                row["section_desc"] = old.strip()
            row["pdf_url"] = NIA_PDF
        yield row


def constitution():
    import pymupdf

    pages = [page.get_text() for page in pymupdf.open(ROOT / "COI.pdf")]
    assert len(pages) == 402
    parts, notes, offsets = [], {}, {}
    for i in range(32, 283):
        page, _, note = pages[i].partition("___")
        notes[i + 1] = note.strip("_ \n")
        lines = page.splitlines()
        start = next(
            j for j, line in enumerate(lines[:6]) if line.strip() == str(i - 30)
        )
        page = "\n".join(lines[start + 1 :])
        if i == 141:  # Omitted Part VII; no operative Article 238 in this edition.
            assert "Omitted by" in note
            page = ""
        offsets[i + 1] = sum(map(len, parts))
        parts.append(page + "\n")
    text = "".join(parts)
    # Superscript amendment markers merged with article numbers in this edition.
    pattern = r"(?m)^ *(?:\d+\*?\[|\[)?(\d{1,4}[A-Z]*)\.\s*"
    fixes = {
        "731D": "31D",
        "132A": "32A",
        "4268A": "268A",
        "3329A": "329A",
        "3359A": "359A",
    }
    matches = list(re.finditer(pattern, text))
    nums = [fixes.get(m[1], m[1]) for m in matches]
    assert len(set(nums)) == len(nums) and set(map(str, range(1, 396))) - set(nums) == {
        "238"
    }
    for j, (m, num) in enumerate(zip(matches, nums)):
        end = matches[j + 1].start() if j + 1 < len(matches) else len(text)
        raw = text[m.end() : end].strip()
        raw = re.split(r"(?m)^(?:\d+\[)?(?:PART\s+[IVX]|CHAPTER\s+[IVX])", raw)[0]
        raw = re.sub(r"\s+", " ", raw).strip()
        title, *rest = re.split(r"\.\s*(?:—|––|-)", raw, 1)
        if rest and not re.search(r"[.\]”*;:]$", rest[0]):
            rest[0] = re.sub(r"(?<=[.\]]) [A-Z][A-Za-z ,\-]+$", "", rest[0])
        first = max(i for i, off in offsets.items() if off <= m.start())
        last = max(i for i, off in offsets.items() if off < end)
        status = "candidate"
        if re.search(r"\bOmitted by\b|^Omitted\b", rest[0] if rest else raw, re.I):
            status = "historical"
        elif (
            not rest
            or num in {"124A", "124B", "124C", "370", "31C", "232"}
            or re.fullmatch("243Z[H-T]", num)
        ):
            status = "review"
        yield dict(
            law_code="CONSTITUTION",
            act_name="Constitution of India",
            article_number=num,
            section_number=num,
            section_title=title,
            section_desc=rest[0].strip() if rest else raw,
            status=status,
            source_url=f"{PDF}#page={first}",
            edition="2024-05-01",
            page_notes={i: notes[i] for i in range(first, last + 1) if notes[i]},
        )


def validate():
    rows = [r for c in ACTS for r in statutes(c)] + list(constitution())
    seen = set()
    assert len(rows) == 2247
    assert len({(r["law_code"], r["section_number"]) for r in rows}) == len(rows)
    for row in rows:
        if row["status"] == "candidate":
            assert row.get("pdf_match", True)
        n = row["section_number"]
        assert re.fullmatch(r"\d+[A-Z]*", n)
        body = row["section_desc"]
        if (
            not row["section_title"]
            or len(body) < 20
            or "\ufffd" in body
            or not body.strip()
        ):
            row["status"] = "review"
        key = row["law_code"], " ".join(body.split())
        if key in seen and row["status"] == "candidate":
            row["status"] = "review"
        seen.add(key)
    for code in [*ACTS, "CONSTITUTION"]:
        group = [r for r in rows if r["law_code"] == code]
        print(
            code,
            len(group),
            Counter(r["status"] for r in group),
            [r["section_number"] for r in group if r["status"] == "review"],
        )
        save(code + ".json", group)
    print("NIA matches", sum(r.get("local_match", False) for r in rows))
    save("review.json", [r for r in rows if r["status"] != "candidate"])
    save(
        "manifest.json",
        {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in ROOT.iterdir()
            if p.suffix in (".pdf", ".raw", ".json") and p.name != "manifest.json"
        },
    )


def stage(check=False):
    manifest = read("manifest.json")
    assert all(c + ".json" in manifest for c in [*ACTS, "CONSTITUTION"])
    for name, digest in manifest.items():
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest, name
    os.environ.update(
        HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", ANONYMIZED_TELEMETRY="False"
    )
    from app.rag.vectorstore import ChromaVectorStore
    import torch

    torch.set_num_threads(4)
    store = ChromaVectorStore(
        collection_name="legal_documents_staging",
        persist_directory=str(ROOT / "chroma"),
    )
    collection = store.collection
    model = store.embedding_service.model
    assert model.get_sentence_embedding_dimension() == 384
    assert "all-MiniLM-L6-v2" in store.embedding_service.model_name
    records = {}
    for code in [*ACTS, "CONSTITUTION"]:
        for row in read(code + ".json"):
            if row["status"] != "candidate":
                continue
            n = row["section_number"]
            kind = "Article" if code == "CONSTITUTION" else "Section"
            header = f"{code} {kind} {n}\nTitle: {row['section_title']}\n\n"
            body = row["section_desc"]
            meta = {
                k: v
                for k, v in row.items()
                if isinstance(v, str) and k != "section_desc"
            }
            meta["section_id"] = f"{code}_{n}"
            tokens = model.tokenizer(
                body,
                add_special_tokens=False,
                return_offsets_mapping=True,
                verbose=False,
            )["offset_mapping"]
            width = model.max_seq_length - len(model.tokenizer(header)["input_ids"]) - 3
            assert width > 40
            for idx, start in enumerate(range(0, len(tokens), width - 20)):
                key = f"{code}_{n}_{idx:04d}"
                assert key not in records
                end = (
                    tokens[start + width][0]
                    if start + width < len(tokens)
                    else len(body)
                )
                doc = header + body[tokens[start][0] : end]
                assert (
                    len(model.tokenizer(doc, verbose=False)["input_ids"])
                    <= model.max_seq_length
                )
                records[key] = (doc, dict(meta, chunk_index=idx))
                if start + width >= len(tokens):
                    break
    print("chunks", len(records), flush=True)
    if not check:
        assert not collection.count(), "Use a fresh staging directory"
        keys = list(records)
        for i in range(0, len(keys), 128):
            ids = keys[i : i + 128]
            docs, metas = zip(*(records[k] for k in ids))
            vectors = model.encode(
                list(docs),
                normalize_embeddings=True,
                batch_size=24,
                show_progress_bar=False,
            )
            collection.add(
                ids=ids,
                documents=list(docs),
                metadatas=list(metas),
                embeddings=vectors.tolist(),
            )
            print(i + len(ids), flush=True)
    result = collection.get(include=["documents", "metadatas"])
    assert len(result["ids"]) == len(records)
    for key, doc, meta in zip(result["ids"], result["documents"], result["metadatas"]):
        assert records[key] == (doc, meta), key
    print("roundtrip passed")
    regressions(store)


def regressions(store):
    import asyncio
    from app.agents.nodes import node_extract_citations, _docs_to_dict_list
    from unittest.mock import patch
    from app.agents.nodes import _provision_filter
    from app.rag import vectorstore

    cases = {
        "BNS_303": "take dishonestly",
        "BNSS_173": "commission of a cognizable",
        "BSA_63": "electronic record",
        "CPC_9": "civil nature",
        "HMA_13": "decree of divorce",
        "IDA_10": "dissolved",
        "MVA_166": "compensation",
        "NIA_138": "cheque drawn",
        "CONSTITUTION_21": "except according to procedure established by law",
        "CONSTITUTION_21A": "free and compulsory education",
        "BNS_72": "recognised welfare institution",
        "BNSS_58": "twenty-four hours",
        "BNSS_531": "repealed",
    }
    with patch.object(vectorstore, "_default_store", store):
        for key, phrase in cases.items():
            code, n = key.split("_")
            query = "Article " + n if code == "CONSTITUTION" else f"{code} Section {n}"
            hits = vectorstore.search_vectorstore(
                query, 100, _provision_filter(query), exact_provision=True
            )
            assert hits and all(h.metadata.doc_id == key for h in hits), key
            row = next(r for r in read(code + ".json") if r["section_number"] == n)
            assert all(h.metadata.source_url == row["source_url"] for h in hits), key
            assert phrase in " ".join(" ".join(h.text for h in hits).lower().split()), (
                key
            )
        for query in [
            "Article 999",
            "BNS Section 999",
            "NIA Section 81A",
            "HMA Section 6",
        ]:
            assert not vectorstore.search_vectorstore(
                query, 5, _provision_filter(query), exact_provision=True
            )
        print("13 provision/source checks and 4 exclusions passed")
        hits = store.search("protection of life and personal liberty", 5)
        assert any(h.metadata.doc_id == "CONSTITUTION_21" for h in hits)
        print("semantic Article 21 passed")
        for n in ("21", "21A", "239AA"):
            query = "Article " + n
            hits = vectorstore.search_vectorstore(
                query, 100, _provision_filter(query), exact_provision=True
            )
            assert hits and all(h.metadata.section == n for h in hits)
            result = asyncio.run(
                node_extract_citations(
                    dict(final_answer=query, retrieved_docs=_docs_to_dict_list(hits))
                )
            )
            (citation,) = result["citations"]
            assert (
                citation["section"] == n
                and citation["source_url"] == hits[0].metadata.source_url
            )
        print("3 constitutional citation checks passed")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Validation requires Python assertions")
    ROOT.mkdir(parents=True, exist_ok=True)
    if not (ROOT / ".gitignore").exists():
        (ROOT / ".gitignore").write_text("*\n")
    {
        "fetch": fetch,
        "validate": validate,
        "index": stage,
        "check": lambda: stage(True),
    }[sys.argv[1]]()
