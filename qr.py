"""Lightweight pure-Python QR code SVG generator (Byte mode, ECC Level L)."""

import html

# GF(256) exp/log tables with primitive polynomial 0x11D
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]

# Version table for ECC Level L:
# version -> (total_codewords, ec_codewords_per_block, num_blocks_group1, data_cw_g1, num_blocks_g2, data_cw_g2, align_coords)
_VERSION_SPEC_L = {
    1: (26, 7, 1, 19, 0, 0, []),
    2: (44, 10, 1, 34, 0, 0, [6, 18]),
    3: (70, 15, 1, 55, 0, 0, [6, 22]),
    4: (100, 20, 1, 80, 0, 0, [6, 26]),
    5: (134, 26, 1, 108, 0, 0, [6, 30]),
    6: (172, 18, 2, 68, 0, 0, [6, 34]),
    7: (196, 20, 2, 78, 0, 0, [6, 22, 38]),
    8: (242, 24, 2, 97, 0, 0, [6, 24, 42]),
    9: (292, 30, 2, 116, 0, 0, [6, 26, 46]),
    10: (346, 18, 2, 68, 2, 69, [6, 28, 50]),
}

# Precomputed format info strings for ECC L (01) and masks 0..7 (with BCH + 0x5412 XOR)
_FORMAT_BITS_L = [
    0x77C4,
    0x72F3,
    0x7DAA,
    0x789D,
    0x662F,
    0x6318,
    0x6C41,
    0x6976,
]

# Precomputed version info bits for versions 7..10
_VERSION_BITS = {
    7: 0x07C94,
    8: 0x085BC,
    9: 0x09A99,
    10: 0x0A4D3,
}


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        root = _EXP[i]
        next_poly = [0] * (len(poly) + 1)
        for j, coeff in enumerate(poly):
            next_poly[j] ^= coeff
            next_poly[j + 1] ^= _gf_mul(coeff, root)
        poly = next_poly
    return poly


def _rs_remainder(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    res = list(data) + [0] * ec_len
    for i in range(len(data)):
        factor = res[i]
        if factor != 0:
            for j in range(1, len(gen)):
                res[i + j] ^= _gf_mul(gen[j], factor)
    return res[len(data):]


def _encode_data(payload: bytes) -> tuple[int, list[int]]:
    n = len(payload)
    chosen_version = None
    for ver in range(1, 11):
        _, _, g1_b, g1_d, g2_b, g2_d, _ = _VERSION_SPEC_L[ver]
        data_cap = g1_b * g1_d + g2_b * g2_d
        char_count_bits = 8 if ver <= 9 else 16
        needed_bits = 4 + char_count_bits + 8 * n
        if needed_bits <= data_cap * 8:
            chosen_version = ver
            break
    if chosen_version is None:
        raise ValueError("Payload too long for QR versions 1-10")

    _, ec_len, g1_b, g1_d, g2_b, g2_d, _ = _VERSION_SPEC_L[chosen_version]
    data_cap = g1_b * g1_d + g2_b * g2_d

    bits: list[int] = []

    def add_bits(val: int, count: int) -> None:
        for shift in range(count - 1, -1, -1):
            bits.append((val >> shift) & 1)

    # Mode 0100 (Byte)
    add_bits(0b0100, 4)
    add_bits(n, 8 if chosen_version <= 9 else 16)
    for byte in payload:
        add_bits(byte, 8)

    # Terminator
    remaining = data_cap * 8 - len(bits)
    add_bits(0, min(4, remaining))
    while len(bits) % 8 != 0:
        bits.append(0)

    data_bytes = []
    for i in range(0, len(bits), 8):
        val = 0
        for b in bits[i : i + 8]:
            val = (val << 1) | b
        data_bytes.append(val)

    pad_bytes = [0xEC, 0x11]
    idx = 0
    while len(data_bytes) < data_cap:
        data_bytes.append(pad_bytes[idx % 2])
        idx += 1

    # Split into blocks and compute ECC
    blocks = []
    ec_blocks = []
    offset = 0
    for _ in range(g1_b):
        blk = data_bytes[offset : offset + g1_d]
        offset += g1_d
        blocks.append(blk)
        ec_blocks.append(_rs_remainder(blk, ec_len))
    for _ in range(g2_b):
        blk = data_bytes[offset : offset + g2_d]
        offset += g2_d
        blocks.append(blk)
        ec_blocks.append(_rs_remainder(blk, ec_len))

    interleaved = []
    max_data = max(len(b) for b in blocks)
    for i in range(max_data):
        for blk in blocks:
            if i < len(blk):
                interleaved.append(blk[i])
    for i in range(ec_len):
        for eblk in ec_blocks:
            interleaved.append(eblk[i])

    return chosen_version, interleaved


def _build_matrix(version: int, codewords: list[int]) -> list[list[bool]]:
    size = 17 + 4 * version
    modules: list[list[bool | None]] = [[None] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: bool) -> None:
        modules[r][c] = val
        is_func[r][c] = True

    def draw_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_center = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_func(r, c, in_outer and (on_border or in_center))

    draw_finder(0, 0)
    draw_finder(0, size - 7)
    draw_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        val = i % 2 == 0
        set_func(6, i, val)
        set_func(i, 6, val)

    # Dark module
    set_func(size - 8, 8, True)

    # Alignment patterns
    coords = _VERSION_SPEC_L[version][6]
    for r in coords:
        for c in coords:
            if (r < 9 and c < 9) or (r < 9 and c > size - 10) or (r > size - 10 and c < 9):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = max(abs(dr), abs(dc)) != 1
                    set_func(r + dr, c + dc, val)

    # Reserve format info cells
    for i in range(9):
        if i != 6:
            is_func[8][i] = True
            is_func[i][8] = True
    for i in range(8):
        is_func[8][size - 1 - i] = True
        if i < 7:
            is_func[size - 1 - i][8] = True

    # Version info for v >= 7
    if version >= 7:
        vbits = _VERSION_BITS[version]
        for i in range(18):
            bit = bool((vbits >> i) & 1)
            r = i // 3
            c = size - 11 + (i % 3)
            set_func(r, c, bit)
            set_func(c, r, bit)

    # Place data bits
    bit_stream = []
    for cw in codewords:
        for s in range(7, -1, -1):
            bit_stream.append(bool((cw >> s) & 1))

    bit_idx = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        row_range = range(size - 1, -1, -1) if upward else range(size)
        for row in row_range:
            for dc in (0, -1):
                c = col + dc
                if not is_func[row][c]:
                    bit = bit_stream[bit_idx] if bit_idx < len(bit_stream) else False
                    modules[row][c] = bit
                    bit_idx += 1
        upward = not upward
        col -= 2

    # Choose best mask
    best_mask = 0
    best_penalty = 10**9
    best_grid = None

    for mask in range(8):
        grid = [[False] * size for _ in range(size)]
        for r in range(size):
            for c in range(size):
                val = bool(modules[r][c])
                if not is_func[r][c]:
                    invert = (
                        (mask == 0 and (r + c) % 2 == 0)
                        or (mask == 1 and r % 2 == 0)
                        or (mask == 2 and c % 3 == 0)
                        or (mask == 3 and (r + c) % 3 == 0)
                        or (mask == 4 and ((r // 2) + (c // 3)) % 2 == 0)
                        or (mask == 5 and ((r * c) % 2 + (r * c) % 3) == 0)
                        or (mask == 6 and (((r * c) % 2 + (r * c) % 3) % 2) == 0)
                        or (mask == 7 and (((r + c) % 2 + (r * c) % 3) % 2) == 0)
                    )
                    if invert:
                        val = not val
                grid[r][c] = val

        # Write format info
        fbits = _FORMAT_BITS_L[mask]
        for i in range(15):
            bit = bool((fbits >> i) & 1)
            # Horizontal
            if i < 8:
                grid[8][size - 1 - i] = bit
            elif i < 9:
                grid[8][7] = bit
            else:
                grid[8][14 - i] = bit
            # Vertical
            if i < 6:
                grid[i][8] = bit
            elif i < 8:
                grid[i + 1][8] = bit
            else:
                grid[size - 15 + i][8] = bit

        # Simplified penalty score
        penalty = 0
        for r in range(size):
            run = 1
            for c in range(1, size):
                if grid[r][c] == grid[r][c - 1]:
                    run += 1
                    if run == 5:
                        penalty += 3
                    elif run > 5:
                        penalty += 1
                else:
                    run = 1
        for c in range(size):
            run = 1
            for r in range(1, size):
                if grid[r][c] == grid[r - 1][c]:
                    run += 1
                    if run == 5:
                        penalty += 3
                    elif run > 5:
                        penalty += 1
                else:
                    run = 1
        for r in range(size - 1):
            for c in range(size - 1):
                if grid[r][c] == grid[r + 1][c] == grid[r][c + 1] == grid[r + 1][c + 1]:
                    penalty += 3

        if penalty < best_penalty:
            best_penalty = penalty
            best_mask = mask
            best_grid = grid

    return best_grid  # type: ignore[return-value]


def generate_qr_svg(text: str, box_size: int = 6, border: int = 2) -> str:
    """Return an inline SVG string encoding `text` as a QR code."""
    version, codewords = _encode_data(text.encode("utf-8"))
    grid = _build_matrix(version, codewords)
    n = len(grid)
    total = (n + 2 * border) * box_size
    rects = []
    for r in range(n):
        for c in range(n):
            if grid[r][c]:
                x = (c + border) * box_size
                y = (r + border) * box_size
                rects.append(f'<rect x="{x}" y="{y}" width="{box_size}" height="{box_size}"/>')
    body = "".join(rects)
    title = html.escape(text)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'width="196" height="196" role="img" aria-label="UPI QR Code: {title}">'
        f'<rect width="100%" height="100%" fill="#ffffff" rx="8"/>'
        f'<g fill="#0f172a">{body}</g>'
        f"</svg>"
    )
