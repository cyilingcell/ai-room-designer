"""Recoverable project writes for inventory adoption; paths are fixed, never model supplied."""
import json
import os
from pathlib import Path
import tempfile

from budget_schema import Budget, align_budget
from render_worker.service import atomic_json

STATE="studio-data/inventory-state.json"
JOURNAL="studio-data/inventory-transaction.json"
ALLOWED={"furniture.json","budget.json",STATE,"studio-data/selection.json","backups/furniture-before-studio-adopt.json"}


def target(folder,name):
    root=Path(folder).resolve(); path=root/name
    if name not in ALLOWED or path.is_symlink() or not path.resolve().is_relative_to(root):
        raise ValueError("家具事务包含不允许的路径。")
    return path


def read_state(folder):
    path=Path(folder)/STATE
    if not path.exists(): return {"suppressed_suggestions":[]}
    value=json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value,dict) or set(value)!={"suppressed_suggestions"}:
        raise ValueError("自动搭配状态无效。")
    hidden=value["suppressed_suggestions"]
    if not isinstance(hidden,list) or any(k not in ("nightstand","chair") for k in hidden) or len(set(hidden))!=len(hidden):
        raise ValueError("自动搭配状态无效。")
    return {"suppressed_suggestions":sorted(hidden)}


def read_budget(folder):
    path=Path(folder)/"budget.json"
    return Budget.model_validate_json(path.read_text(encoding="utf-8")) if path.exists() else None


def raw_restore(path,raw):
    if raw is None:
        if path.exists(): path.unlink()
        return
    path.parent.mkdir(parents=True,exist_ok=True)
    name=None
    try:
        with tempfile.NamedTemporaryFile("wb",dir=path.parent,delete=False) as f:
            name=f.name; f.write(raw.encode("utf-8")); f.flush(); os.fsync(f.fileno())
        os.replace(name,path)
    finally:
        if name and Path(name).exists(): Path(name).unlink()


def recover(folder):
    journal=Path(folder)/JOURNAL
    if not journal.exists(): return
    record=json.loads(journal.read_text(encoding="utf-8"))
    if set(record)!={"before"} or not isinstance(record["before"],dict): raise ValueError("家具事务恢复记录无效。")
    paths={name:target(folder,name) for name in record["before"]}
    for name,path in paths.items():
        raw=record["before"][name]
        if raw is not None and not isinstance(raw,str): raise ValueError("家具事务恢复内容无效。")
    for name,path in paths.items(): raw_restore(path,record["before"][name])
    journal.unlink()


def commit(folder,updates,writer):
    recover(folder)
    paths={name:target(folder,name) for name in updates}
    before={name:path.read_bytes().decode("utf-8") if path.exists() else None for name,path in paths.items()}
    journal=Path(folder)/JOURNAL
    atomic_json(journal,{"before":before})
    try:
        for name,value in updates.items():
            paths[name].parent.mkdir(parents=True,exist_ok=True)
            writer(paths[name],value)
    except Exception:
        recover(folder)
        raise
    journal.unlink()


def restored_budget(folder,backup,original,current_items):
    """Keep later edits on retained pieces; recover deleted pieces' prices from the snapshot."""
    now=read_budget(folder); saved=Budget.model_validate(backup["budget"]) if backup.get("budget") is not None else None
    if (now.model_dump() if now else None)==(saved.model_dump() if saved else None): return None
    prices={i.furniture_id:i.price_fen for i in saved.items} if saved else {}
    retained={i.id for i in current_items}&{i.id for i in original}
    if now:
        prices.update({i.furniture_id:i.price_fen for i in now.items if i.furniture_id in retained})
    merged=Budget(currency="CNY",total_fen=now.total_fen if now else saved.total_fen if saved else None,
                  items=[{"furniture_id":i.id,"price_fen":prices.get(i.id)} for i in original])
    return align_budget(merged,[i.id for i in original]).model_dump()
