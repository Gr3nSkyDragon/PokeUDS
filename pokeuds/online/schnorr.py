"""secp256k1 for Nostr: x-only public keys, BIP-340 Schnorr signatures, and the shared secret of two keys.

Secret and public keys are 32 bytes; a public key is the x coordinate of the point with even y (BIP-340, "x-only").

Pure Python, and quick enough to check a page of listings while the player waits, a millisecond or two each: points are
added in Jacobian coordinates, (X, Y, Z) for x = X / Z**2 and y = Y / Z**3, which need one division at the end in place
of one an addition, and a multiple is taken in windowed digits (``_digits``), most of them 0, which add nothing.
"""

from __future__ import annotations

import functools
import hashlib
import os

P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
G = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
     0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)
Point = tuple[int, int]
Jacobian = tuple[int, int, int]
INFINITY: Jacobian = (1, 1, 0)          # any point whose Z is 0
WINDOW, G_WINDOW = 5, 8                 # bits of a digit: for any point, and for G, whose larger table is kept
CHECKED = 4096                          # signatures whose answer is remembered: each relay sends the same events again


def _double(a: Jacobian) -> Jacobian:
    x, y, z = a
    yy = y * y % P
    s = 4 * x * yy % P
    m = 3 * x * x % P
    x3 = (m * m - 2 * s) % P
    return x3, (m * (s - x3) - 8 * yy * yy) % P, 2 * y * z % P


def _add(a: Jacobian, b: Point) -> Jacobian:
    x1, y1, z1 = a
    x2, y2 = b
    if not z1:
        return x2, y2, 1
    zz = z1 * z1 % P
    h = (x2 * zz - x1) % P
    r = (y2 * zz * z1 - y1) % P
    if not h:                           # the same x: the same point, or its opposite
        return INFINITY if r else _double(a)
    hh = h * h % P
    hhh = h * hh % P
    v = x1 * hh % P
    x3 = (r * r - hhh - 2 * v) % P
    return x3, (r * (v - x3) - y1 * hhh) % P, z1 * h % P


def _affine(a: Jacobian) -> Point:
    x, y, z = a
    one = pow(z, -1, P)
    return x * one * one % P, y * one * one * one % P


def _odd_multiples(point: Point, window: int) -> list[Point]:
    """1, 3, 5... times ``point``: what a digit of ``window`` bits can ask for."""
    twice = _affine(_double((*point, 1)))
    multiples = [point]
    while len(multiples) < 1 << window - 2:
        multiples.append(_affine(_add((*multiples[-1], 1), twice)))
    return multiples


_multiples_of_g = functools.cache(lambda: _odd_multiples(G, G_WINDOW))


def _digits(k: int, window: int) -> list[int]:
    """``k`` in digits of the powers of two, lowest first: each is 0, or odd with a sign and less than ``window`` bits,
    and any ``window`` in a row hold at most one that is not 0 (the windowed non-adjacent form)."""
    digits = []
    while k:
        digit = 0
        if k & 1:
            digit = k & (1 << window) - 1
            if digit >> window - 1:
                digit -= 1 << window
            k -= digit
        digits.append(digit)
        k >>= 1
    return digits


def _sum(g: int, k: int = 0, point: Point = G) -> Point | None:
    """g * G + k * point; None is the point at infinity."""
    terms = [(_digits(g, G_WINDOW), _multiples_of_g())]
    if k:
        terms.append((_digits(k, WINDOW), _odd_multiples(point, WINDOW)))
    total = INFINITY
    for i in reversed(range(max(len(digits) for digits, _ in terms))):
        total = _double(total)
        for digits, multiples in terms:
            if i < len(digits) and (digit := digits[i]):
                x, y = multiples[abs(digit) >> 1]
                total = _add(total, (x, y if digit > 0 else P - y))
    return _affine(total) if total[2] else None


def _lift_x(x: int) -> Point | None:
    """The curve point with this x and an even y, or None when x is not on the curve."""
    if x >= P:
        return None
    y_sq = (pow(x, 3, P) + 7) % P
    y = pow(y_sq, (P + 1) // 4, P)
    if y * y % P != y_sq:
        return None
    return x, y if y % 2 == 0 else P - y


def _tagged(tag: str, data: bytes) -> bytes:
    digest = hashlib.sha256(tag.encode()).digest()
    return hashlib.sha256(digest + digest + data).digest()


def _secret(secret: bytes) -> int:
    d = int.from_bytes(secret, "big")
    if len(secret) != 32 or not 1 <= d < N:
        raise ValueError("a secret key is 32 bytes, between 1 and the curve's order")
    return d


def new_secret() -> bytes:
    while True:
        secret = os.urandom(32)
        if 1 <= int.from_bytes(secret, "big") < N:
            return secret


def public_key(secret: bytes) -> bytes:
    """The x-only public key of a secret key."""
    return _sum(_secret(secret))[0].to_bytes(32, "big")


def sign(secret: bytes, message: bytes, aux: bytes | None = None) -> bytes:
    """BIP-340: the 64-byte signature of a 32-byte message. ``aux`` is the fresh randomness (default: random)."""
    if len(message) != 32:
        raise ValueError("the message to sign is 32 bytes")
    aux = os.urandom(32) if aux is None else aux
    d = _secret(secret)
    point = _sum(d)
    if point[1] % 2:
        d = N - d
    px = point[0].to_bytes(32, "big")
    t = (d ^ int.from_bytes(_tagged("BIP0340/aux", aux), "big")).to_bytes(32, "big")
    k = int.from_bytes(_tagged("BIP0340/nonce", t + px + message), "big") % N
    if k == 0:
        raise ValueError("no nonce: sign again")
    r = _sum(k)
    if r[1] % 2:
        k = N - k
    rx = r[0].to_bytes(32, "big")
    e = int.from_bytes(_tagged("BIP0340/challenge", rx + px + message), "big") % N
    signature = rx + ((k + e * d) % N).to_bytes(32, "big")
    if not verify(px, message, signature):
        raise ValueError("the signature made does not verify")
    return signature


@functools.lru_cache(maxsize=CHECKED)
def verify(public: bytes, message: bytes, signature: bytes) -> bool:
    if len(public) != 32 or len(message) != 32 or len(signature) != 64:
        return False
    point = _lift_x(int.from_bytes(public, "big"))
    r = int.from_bytes(signature[:32], "big")
    s = int.from_bytes(signature[32:], "big")
    if point is None or r >= P or s >= N:
        return False
    e = int.from_bytes(_tagged("BIP0340/challenge", signature[:32] + public + message), "big") % N
    found = _sum(s, N - e, point)
    return found is not None and found[1] % 2 == 0 and found[0] == r


def shared_x(secret: bytes, public: bytes) -> bytes:
    """The x coordinate both sides get from their own secret and the other's public key (ECDH). The same whichever
    of a point's two y values each side lifts, so x-only keys are enough."""
    point = _lift_x(int.from_bytes(public, "big"))
    if point is None:
        raise ValueError("not a public key on the curve")
    return _sum(0, _secret(secret), point)[0].to_bytes(32, "big")
