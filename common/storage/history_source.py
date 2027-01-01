"""在会话文件内绑定消息来源。仅依赖写入方核实后的来源，不读取平台对象。"""

import sqlite3


def verify_source(db: sqlite3.Connection, source_id: str) -> None:
    """已绑定的文件拒绝来源缺失或变更。旧版没有此表，首次提供可信来源时绑定。"""

    db.execute("""
        CREATE TABLE IF NOT EXISTS history_source (
            id INTEGER PRIMARY KEY CHECK (id=1),
            source_id TEXT NOT NULL CHECK (length(source_id)>0)
        )
    """)
    stored = db.execute("SELECT source_id FROM history_source WHERE id=1").fetchone()
    if stored is not None:
        if stored[0] != source_id:
            raise ValueError("消息来源与历史文件绑定的来源不一致，已拒绝写入与清理")
    elif source_id:
        db.execute("INSERT INTO history_source(id,source_id) VALUES (1,?)", (source_id,))
