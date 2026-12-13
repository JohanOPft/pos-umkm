"""Render Code 39 labels as self-contained SVG markup."""


CODE39_PATTERNS = {
    "0": 0x034, "1": 0x121, "2": 0x061, "3": 0x160, "4": 0x031,
    "5": 0x130, "6": 0x070, "7": 0x025, "8": 0x124, "9": 0x064,
    "A": 0x109, "B": 0x049, "C": 0x148, "D": 0x019, "E": 0x118,
    "F": 0x058, "G": 0x00D, "H": 0x10C, "I": 0x04C, "J": 0x01C,
    "K": 0x103, "L": 0x043, "M": 0x142, "N": 0x013, "O": 0x112,
    "P": 0x052, "Q": 0x007, "R": 0x106, "S": 0x046, "T": 0x016,
    "U": 0x181, "V": 0x0C1, "W": 0x1C0, "X": 0x091, "Y": 0x190,
    "Z": 0x0D0, "-": 0x085, ".": 0x184, " ": 0x0C4, "$": 0x0A8,
    "/": 0x0A2, "+": 0x08A, "%": 0x02A, "*": 0x094,
}


def code39_svg(value):
    """Return a Code 39 SVG, or an empty string for unsupported characters."""
    value = str(value).upper()
    if not value or any(character not in CODE39_PATTERNS for character in value):
        return ""

    encoded = f"*{value}*"
    narrow = 1
    wide = 3
    quiet_zone = 10
    module_width = 2
    height = 120
    position = quiet_zone
    bars = []

    for char_index, character in enumerate(encoded):
        pattern = CODE39_PATTERNS[character]
        for element in range(9):
            element_width = wide if pattern & (1 << (8 - element)) else narrow
            if element % 2 == 0:
                bars.append(
                    f'<rect x="{position * module_width}" y="0" '
                    f'width="{element_width * module_width}" height="{height}" />'
                )
            position += element_width
        if char_index < len(encoded) - 1:
            position += narrow

    total_width = (position + quiet_zone) * module_width
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" role="img" '
        f'aria-label="Barcode Code 39" viewBox="0 0 {total_width} {height}" '
        f'width="{total_width}" height="{height}" shape-rendering="crispEdges">'
        f'<rect width="100%" height="100%" fill="#fff" />'
        f'<g fill="#000">{"".join(bars)}</g></svg>'
    )
