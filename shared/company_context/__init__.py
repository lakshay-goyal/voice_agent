"""Company policies and caller memory, written into the assistant's prompt at call start.

Answers that are already in the prompt cost the caller no waiting time, and the
rules in the same block keep the voice model from inventing the rest.
loader.py reads and guards, repository.py holds the SQL, prompt_block.py formats.
"""

from shared.company_context.loader import load_company_context, load_company_context_or_none

__all__ = ["load_company_context", "load_company_context_or_none"]
