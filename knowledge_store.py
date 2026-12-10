"""SQLite 资料版本库 + 中英分词 BM25。权限先于检索；不调用外部服务。"""
import hashlib
import json
import math
import re
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from knowledge_schema import DocumentInput, today_cn


@dataclass(frozen=True)
class KnowledgeScope:
    # 由服务端绑定，禁止从请求 JSON 或自报身份的请求头取得。
    owner_id: str = "local-user"
    project_id: str = "local-room"


def tokens(text):
    result = re.findall(r"[a-z0-9]+(?:\.[0-9]+)*", text.lower())
    for run in re.findall(r"[\u3400-\u9fff]+", text):
        result.extend(run[i:i + 2] for i in range(len(run) - 1))
    return result


def chunks(text):
    """相邻短行合并保留上下文，空行分段；所有偏移对应完整入库原文。"""
    offset, pending, pending_start, pending_line, last_line = 0, "", 0, 0, 0

    def packed(value, start, first_line, final_line):
        value = value.rstrip("\r\n")
        return {"text": value, "line": first_line, "end_line": final_line,
                "start": start, "end": start + len(value)}

    for line_no, line in enumerate(text.splitlines(keepends=True), 1):
        body = line.rstrip("\r\n")
        if not body.strip() or len(body) > 650 or len(pending) + len(line) > 650:
            if pending:
                yield packed(pending, pending_start, pending_line, last_line)
                pending = ""
        if len(body) > 650:
            for start in range(0, len(body), 650):
                part = body[start:start + 650]
                if part.strip():
                    yield packed(part, offset + start, line_no, line_no)
        elif body.strip():
            if not pending:
                pending_start, pending_line = offset, line_no
            pending += line
            last_line = line_no
        offset += len(line)
    if pending:
        yield packed(pending, pending_start, pending_line, last_line)


class KnowledgeStore:
    def __init__(self, path: Path, scope=KnowledgeScope()):
        self.path, self.scope = Path(path), scope

    @contextmanager
    def connection(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=15)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("""CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, project TEXT NOT NULL,
                visibility TEXT NOT NULL, revision INTEGER NOT NULL, status TEXT NOT NULL,
                payload TEXT NOT NULL, digest TEXT NOT NULL, review_note TEXT NOT NULL,
                updated TEXT NOT NULL)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS history (
                id TEXT NOT NULL, revision INTEGER NOT NULL, snapshot TEXT NOT NULL,
                PRIMARY KEY (id, revision))""")
            conn.execute("CREATE INDEX IF NOT EXISTS scope_idx ON documents(owner, project, status)")
            yield conn

    def _where(self):
        return "(visibility = 'public' OR (owner = ? AND project = ?))"

    def _params(self):
        return (self.scope.owner_id, self.scope.project_id)

    @staticmethod
    def unpack(row):
        if row is None:
            raise KeyError("资料不存在或无权访问。")
        record = dict(row)
        record["document"] = json.loads(record.pop("payload"))
        return record

    def list(self, *, reviewed_only=False):
        with self.connection() as conn:
            rows = conn.execute("SELECT * FROM documents WHERE " + self._where() +
                                (" AND status = 'reviewed'" if reviewed_only else "") +
                                " ORDER BY id", self._params()).fetchall()
        return [self.unpack(row) for row in rows]

    def get(self, doc_id):
        with self.connection() as conn:
            return self.unpack(conn.execute("SELECT * FROM documents WHERE id = ? AND " +
                                           self._where(), (doc_id, *self._params())).fetchone())

    def add(self, document: DocumentInput, *, seed_id=None):
        payload = document.model_dump_json()
        digest = hashlib.sha256(payload.encode()).hexdigest()
        visibility = "public" if seed_id else "private"
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # 去重仅在调用者的作用域内进行，不能暴露其他项目的存在。
            duplicate = conn.execute("SELECT * FROM documents WHERE digest = ? AND visibility = ? AND owner = ? AND project = ?",
                (digest, visibility, "system" if seed_id else self.scope.owner_id,
                 "public" if seed_id else self.scope.project_id)).fetchone()
            if duplicate:
                return self.unpack(duplicate), False
            if seed_id:
                existing = conn.execute("SELECT * FROM documents WHERE id = ?", (seed_id,)).fetchone()
                if existing:
                    return self.unpack(existing), False
            doc_id = seed_id or uuid4().hex
            conn.execute("INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?,?)", (
                doc_id, "system" if seed_id else self.scope.owner_id,
                "public" if seed_id else self.scope.project_id, visibility, 1,
                "reviewed" if seed_id else "draft", payload, digest,
                "公开原文已核对；非专业设计复核。" if seed_id else "待核对来源与适用条件。", today_cn()))
            record = self.unpack(conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone())
            conn.execute("INSERT INTO history VALUES (?,?,?)", (doc_id, 1, json.dumps(record, ensure_ascii=False)))
            return record, True

    def update(self, doc_id, expected_revision, *, document=None, status=None, note=None):
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            old = self.unpack(conn.execute("SELECT * FROM documents WHERE id = ? AND " +
                                          self._where(), (doc_id, *self._params())).fetchone())
            if old["visibility"] == "public":
                raise PermissionError("内置公共资料只读；如需修改，请导入一份私有副本。")
            if old["revision"] != expected_revision:
                raise ValueError("资料版本已变化，请刷新资料列表。")
            payload = (document or DocumentInput.model_validate(old["document"])).model_dump_json()
            conn.execute("""UPDATE documents SET revision = ?, status = ?, payload = ?, digest = ?,
                            review_note = ?, updated = ? WHERE id = ?""", (
                expected_revision + 1, "draft" if document else status, payload,
                hashlib.sha256(payload.encode()).hexdigest(), note or "内容更新，需重新审核。", today_cn(), doc_id))
            record = self.unpack(conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone())
            conn.execute("INSERT INTO history VALUES (?,?,?)", (doc_id, record["revision"], json.dumps(record, ensure_ascii=False)))
            return record

    def history(self, doc_id):
        self.get(doc_id)  # 历史也必须经过当前作用域的权限校验。
        with self.connection() as conn:
            return [json.loads(r[0]) for r in conn.execute(
                "SELECT snapshot FROM history WHERE id = ? ORDER BY revision DESC", (doc_id,))]

    def search(self, question, domain=None, limit=6):
        # 这里得到的所有行已经过 SQL 权限与审核状态过滤。
        docs = [r for r in self.list(reviewed_only=True) if domain is None or r["document"]["domain"] == domain]
        corpus = []
        for record in docs:
            doc = record["document"]
            for index, chunk in enumerate(chunks(doc["text"])):
                terms = tokens(chunk["text"])
                corpus.append((record, index, chunk, Counter(terms), len(terms)))
        if not corpus:
            return []
        query = set(tokens(question))
        average = sum(row[4] for row in corpus) / len(corpus) or 1
        frequency = Counter(term for _, _, _, counts, _ in corpus for term in query if term in counts)
        ranked = []
        for record, index, chunk, counts, length in corpus:
            score = 0.0
            for term in query & counts.keys():
                idf = math.log(1 + (len(corpus) - frequency[term] + .5) / (frequency[term] + .5))
                score += idf * counts[term] * 2.2 / (counts[term] + 1.2 * (.25 + .75 * length / average))
            if score > 0:
                ranked.append((score, record, index, chunk))
        ranked.sort(key=lambda r: (-r[0], r[1]["id"], r[2]))
        # 防止同一资料淹没结果。
        counts, hits = Counter(), []
        for score, record, index, chunk in ranked:
            if counts[record["id"]] >= 2:
                continue
            counts[record["id"]] += 1
            doc = record["document"]
            hits.append({"citation_id": f"{record['id']}@{record['revision']}:{index + 1}",
                "document_id": record["id"], "revision": record["revision"],
                "title": doc["title"], "domain": doc["domain"], "source": doc["source"],
                "source_url": doc["source_url"], "source_date": doc["source_date"],
                "applicable_to": doc["applicable_to"], "visibility": record["visibility"],
                "score": round(score, 4), **chunk})
            if len(hits) >= limit:
                break
        return hits
