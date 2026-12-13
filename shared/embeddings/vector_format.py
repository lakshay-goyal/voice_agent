"""
Turn a Python list of floats into the text format pgvector understands.

asyncpg does not know the `vector` type, so we send vectors as text like
'[0.1,0.2,0.3]' and cast them in SQL with `$1::vector`. No extra package needed.
"""


def to_pgvector_literal(vector: list[float]) -> str:
    numbers = ",".join(f"{value:.6f}" for value in vector)
    return f"[{numbers}]"
