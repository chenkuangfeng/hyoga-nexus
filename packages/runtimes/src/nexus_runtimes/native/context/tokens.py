"""Shared conservative text estimate for context planning; provider usage remains authoritative."""


def estimate_tokens(text: str) -> int:
    """Conservatively estimate tokens from UTF-8 text without treating every byte as a token.

    Roughly one token per three UTF-8 bytes is deliberately above typical English token density while
    counting common CJK characters close to one token each. Provider usage replaces this estimate as
    soon as a response arrives.
    """
    size = len(text.encode('utf-8'))
    return (size + 2) // 3
