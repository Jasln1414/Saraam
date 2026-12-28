from django import template

register = template.Library()

# Define a mapping of color names to hex values
COLOR_HEX_MAP = {
    "red": "#c8202f",
    "green": "#2e8b57",
    "blue": "#2563c9",
    "yellow": "#f2c21a",
    "cyan": "#19b5c9",
    "magenta": "#c9308f",
    "black": "#1c1c1c",
    "white": "#ffffff",
    "gray": "#8a8d93",
    "grey": "#8a8d93",
    "silver": "#c5c9cf",
    "gold": "#d4a52f",
    "purple": "#7b3fa0",
    "orange": "#f08a24",
    "pink": "#f48fb1",
    "coral": "#ff7f6b",
    "maroon": "#7a1f35",
    "brown": "#7b4a2d",
    "beige": "#e6d5b8",
    "cream": "#f6ead0",
    "navy": "#1c2f5c",
    "aqua": "#4fd1c5",
    "teal": "#12787c",
    "olive": "#6b7038",
}
MANY_COLORS = "conic-gradient(#e4405f, #f2c21a, #2e8b57, #2563c9, #7b3fa0, #e4405f)"

@register.filter(name='color_hex')
def color_hex(value):
    """The colour to paint a dot with. Several or unknown colours get a rainbow dot."""
    return COLOR_HEX_MAP.get(str(value).strip().lower(), MANY_COLORS)
