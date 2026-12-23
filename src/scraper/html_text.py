"""Conversión de HTML a texto, común a todos los lectores de ofertas."""

import re

from bs4 import NavigableString, Tag

# Etiquetas que empiezan línea nueva. Las demás (strong, span, a…) no parten la frase.
BLOCK_TAGS = {
    'address', 'article', 'aside', 'blockquote', 'body', 'caption', 'dd', 'details', 'div', 'dl',
    'dt', 'fieldset', 'figcaption', 'figure', 'footer', 'form', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
    'header', 'hr', 'legend', 'main', 'menu', 'nav', 'ol', 'option', 'p', 'pre', 'section',
    'summary', 'table', 'tbody', 'tfoot', 'thead', 'title', 'tr', 'ul',
}
HIDDEN_TAGS = {'script', 'style', 'noscript', 'template'}


def html_to_text(element: Tag) -> str:
    """Convierte HTML a texto con una línea por bloque y '- ' delante de cada <li>."""
    lines = (re.sub(r'[^\S\n]+', ' ', line).strip() for line in _render(element).split('\n'))
    return '\n'.join(line for line in lines if line)


def _render(node, preformatted: bool = False) -> str:
    """Texto de un nodo HTML; los saltos sobrantes los elimina html_to_text."""
    if isinstance(node, NavigableString):
        # Los comentarios y el doctype son subclases de NavigableString
        if type(node) is not NavigableString:
            return ''
        # Un salto de línea en el código HTML equivale a un espacio, salvo en <pre>
        return str(node) if preformatted else re.sub(r'\s+', ' ', node)
    if node.name in HIDDEN_TAGS:
        return ''
    if node.name == 'br':
        return '\n'

    preformatted = preformatted or node.name == 'pre'
    content = ''.join(_render(child, preformatted) for child in node.children)
    if node.name == 'li':
        # Hay ofertas que escriben su propia viñeta dentro del <li>
        content = re.sub(r'^[•·▪▫◦‣►●○■]\s*', '', content.strip())
        if not content:
            return ''
        # Si solo contiene otra lista, ya trae su marca
        return f'\n{content}\n' if content.startswith('- ') else f'\n- {content}\n'
    if node.name in ('td', 'th'):
        return f' {content} '
    if node.name in BLOCK_TAGS:
        return f'\n{content}\n'
    return content


def html_to_line(element: Tag) -> str:
    """Como html_to_text, pero en una sola línea y sin viñetas: para títulos, empresas o ubicaciones"""
    return ' '.join(line.removeprefix('- ') for line in html_to_text(element).split('\n'))
