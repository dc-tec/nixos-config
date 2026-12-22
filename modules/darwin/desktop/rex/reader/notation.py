"""Convert math and diagrams to text cells without loading remote content."""

import os
import re
import subprocess
import xml.etree.ElementTree as ET
from functools import lru_cache

from latex2mathml.converter import convert

SUP = dict(zip("0123456789+-−=()in", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁼⁽⁾ⁱⁿ", strict=True))
SUB = dict(
    zip(
        "0123456789+-−=()aehijklmnoprstuvx",
        "₀₁₂₃₄₅₆₇₈₉₊₋₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ",
        strict=True,
    )
)


def script(s, upper):
    mapping = SUP if upper else SUB
    if all(c in mapping for c in s):
        return "".join(mapping[c] for c in s)
    return ("^" if upper else "_") + "(" + s + ")"


def group(s):
    return s if len(s) == 1 else "(" + s + ")"


def formula(element):
    tag = element.tag.split("}")[-1]
    parts = [formula(child) for child in element]
    if tag in ("mi", "mo", "mn", "mtext", "ms"):
        return element.text or ""
    if tag == "mspace":
        return " "
    if tag in ("math", "mrow", "mstyle", "mtd"):
        return "".join(parts)
    if tag == "mtr":
        return ", ".join(parts)
    if tag == "mtable":
        return "; ".join(parts)
    if tag == "mfrac":
        return group(parts[0]) + "⁄" + group(parts[1])
    if tag == "msqrt":
        return "√" + group("".join(parts))
    if tag == "mroot":
        return script(parts[1], True) + "√" + group(parts[0])
    if tag in ("msubsup", "munderover"):
        return parts[0] + script(parts[1], False) + script(parts[2], True)
    if tag in ("mover", "munder") and element.get("accent") == "true":
        mark = {"^": "\u0302", "→": "\u20d7", "¯": "\u0305", "~": "\u0303"}.get(
            parts[1]
        )
        if mark and len(parts[0]) == 1:
            return parts[0] + mark
        raise ValueError("Unsupported accent")
    if tag in ("msup", "msub", "munder", "mover"):
        return parts[0] + script(parts[1], tag in ("msup", "mover"))
    raise ValueError("Unsupported notation")


@lru_cache(maxsize=256)
def math_text(tex):
    # Leave unsupported TeX visible. Never invoke a TeX engine.
    if len(tex) > 2048 or re.search(
        r"\\(?:def|newcommand|renewcommand|input|include|href)\b", tex
    ):
        return tex
    try:
        result = formula(ET.fromstring(convert(tex.strip())))
        if result and not re.search(
            r"[\\\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", result
        ):
            return result
    except Exception:  # noqa: BLE001
        # The converter raises several different exceptions for partial input.
        return tex
    return tex


@lru_cache(maxsize=16)
def mermaid(text):
    if len(text) > 16384 or text.count("\n") > 250:
        return []
    try:
        diagram = subprocess.run(
            [os.environ["REX_MERMAID"]],
            input=text,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=True,
        )
    except (OSError, KeyError, subprocess.SubprocessError):
        return []
    clean = re.sub(
        r"[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", "", diagram.stdout
    )
    return [line.rstrip() for line in clean.strip("\n").splitlines()]
