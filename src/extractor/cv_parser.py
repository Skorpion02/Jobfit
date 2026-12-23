import logging
import re
import unicodedata
from typing import Dict, List, Optional

import pdfplumber
import PyPDF2
from docx import Document
from docx.table import Table

logger = logging.getLogger(__name__)

# Con menos caracteres (sin contar espacios) no hay CV que analizar
MIN_CV_CHARS = 100

# ── Fechas de un empleo: "Julio 2022 - Actual", "Sept. 2021 – Mar. 2023", "07/2022 - Actualidad" ──
_MONTH = (r'(?:ene(?:ro)?|jan(?:uary)?|feb(?:rero|ruary)?|mar(?:zo|ch)?|abr(?:il)?|apr(?:il)?|mayo?|'
          r'jun(?:io|e)?|jul(?:io|y)?|ago(?:sto)?|aug(?:ust)?|sep(?:t(?:iembre|ember)?)?|setiembre|'
          r'oct(?:ubre|ober)?|nov(?:iembre|ember)?|dic(?:iembre)?|dec(?:ember)?)')
_DATE = rf'(?:{_MONTH}[.,]?[\s/-]*(?:del?\s+)?|(?:\d{{1,2}}[/.-]){{1,2}})?(?:19|20)\d{{2}}'
_NOW = r'(?:actualidad|actualmente|actual|presente|present|current|now|hoy|today|en curso)'
_PERIOD_RE = re.compile(
    rf'(?<![\w/])((?:{_DATE}|{_MONTH}\.?)'
    r'(?:\s*[-–—/]+\s*|\s+(?:a|al|hasta|to|until)\s+(?:el\s+|la\s+)?)'
    rf'(?:{_DATE}|{_NOW}))(?!\w)', re.IGNORECASE)
# Duración que suele acompañar a las fechas: "(2 años y 3 meses)"
_DURATION_RE = re.compile(
    r'\(?\s*\d+\s*(?:años?|years?|yrs?|mes(?:es)?|months?|mos?)\b[\s,y]*'
    r'(?:\d+\s*(?:mes(?:es)?|months?|mos?)\b)?\s*\)?', re.IGNORECASE)
_BULLET_RE = re.compile(r'^(?:\(cid:\d+\)|[-–—•*·▪▫◦‣►●○■\uf0b7\uf0a7])\s*(?=\S)')
# Líneas de formación mezcladas con las skills. Palabras enteras: "Sistemas integrados" es una skill
_STUDIES_RE = re.compile(
    r'\b(?:universidad|centro oficial|formación profesional|grado|licenciad[ao]|técnico superior|postgrado)\b',
    re.IGNORECASE)


# Un título no contiene estas palabras después de la primera: "Formación de nuevos empleados",
# "Experiencia con React", "Education Manager", "Idiomas Inglés", "Experiencia de usuario"
_NOT_IN_TITLE = frozenset(
    'con para a al del with for to que es usuario usuarios cliente clientes '
    'engineer developer manager designer coordinator specialist consultant analyst director '
    'architect officer lead assistant trainer teacher '
    'ingles frances aleman italiano portugues catalan castellano espanol chino nativo '
    'english french german italian portuguese spanish chinese native'.split())
# Palabras con las que no acaba un título ni una frase completa
_CONNECTORS = frozenset(
    'y e o u de del en la el las los un una mi mis su sus con para por a al que como '
    'and or of the in with for to my'.split())


def _plain(text: str) -> str:
    """Minúsculas y sin tildes, para comparar palabras"""
    decomposed = unicodedata.normalize('NFD', text.lower())
    return ''.join(c for c in decomposed if not unicodedata.combining(c))


# Países y provincias que confirman que "Valencia, España" es un lugar y "React, Angular" no
_PLACES = frozenset(place.strip() for place in _plain("""
    españa|spain|portugal|francia|france|italia|italy|alemania|germany|reino unido|united kingdom|uk|
    irlanda|ireland|paises bajos|netherlands|belgica|belgium|suiza|switzerland|austria|polonia|andorra|
    estados unidos|united states|usa|eeuu|canada|mexico|argentina|chile|colombia|peru|uruguay|paraguay|
    bolivia|ecuador|venezuela|costa rica|panama|guatemala|honduras|el salvador|nicaragua|cuba|
    republica dominicana|puerto rico|brasil|marruecos|
    a coruña|la coruña|alava|albacete|alicante|almeria|asturias|avila|badajoz|barcelona|bilbao|bizkaia|
    burgos|caceres|cadiz|cantabria|castellon|ceuta|ciudad real|cordoba|cuenca|gijon|girona|gerona|
    gipuzkoa|granada|guadalajara|guipuzcoa|huelva|huesca|illes balears|islas baleares|jaen|la rioja|
    las palmas|leon|lleida|lerida|logroño|lugo|madrid|malaga|melilla|murcia|navarra|ourense|orense|
    oviedo|palencia|palma|pamplona|pontevedra|salamanca|san sebastian|santander|segovia|sevilla|soria|
    tarragona|tenerife|teruel|toledo|valencia|valladolid|vigo|vitoria|vizcaya|zamora|zaragoza
""").split('|'))


class CVReadError(ValueError):
    """El CV no se puede leer. El mensaje se muestra tal cual al usuario."""


def log_exception_without_content(target: logging.Logger, message: str, exc: BaseException) -> None:
    """Registra la traza de `exc` sin su mensaje, que puede citar texto del CV"""
    clean = RuntimeError(f"{type(exc).__name__} (mensaje omitido: podría citar el CV)")
    target.exception(message, exc_info=(RuntimeError, clean, exc.__traceback__), stacklevel=2)


class CVParser:
    def __init__(self):
        # Palabras que dan nombre a cada sección (sin tildes)
        self.sections = {
            'summary': ['perfil', 'resumen', 'summary', 'profile', 'objetivo', 'objective',
                        'sobre mi', 'acerca de mi', 'about me'],
            'experience': ['experiencia', 'experiencias', 'experience', 'employment', 'empleo'],
            'education': ['educacion', 'formacion', 'education', 'estudios', 'titulacion',
                          'titulaciones', 'cualificacion'],
            'skills': ['habilidades', 'competencias', 'aptitudes', 'skills', 'competencies',
                       'conocimientos', 'tecnologias', 'technologies', 'herramientas', 'tools',
                       'idiomas', 'languages'],
            'projects': ['proyectos', 'projects', 'portfolio', 'achievements', 'logros'],
            'certifications': ['certificaciones', 'certificados', 'certifications', 'certificates',
                               'cursos', 'courses', 'licencias', 'licenses'],
            'contact': ['contacto', 'contact', 'datos personales', 'personal details'],
            # Secciones que no se estructuran, pero que cierran la anterior
            'other': ['referencias', 'references', 'intereses', 'interests', 'aficiones', 'hobbies',
                      'publicaciones', 'publications', 'voluntariado', 'informacion adicional'],
        }
        # Solo dan nombre a la sección si no hay otra palabra más clara: "Historial laboral"
        self.weak_sections = {
            'experience': ['trabajo', 'trabajos', 'work', 'laboral', 'trayectoria', 'historial',
                           'history', 'career', 'professional background'],
            'education': ['academico', 'academica', 'academic', 'educational'],
            'skills': ['tecnicas'],
        }
        # Si el título empieza por una de estas, vale aunque el resto no esté en ninguna lista
        self.title_starts = {
            'experience': ['experiencia', 'experiencias', 'experience', 'trayectoria'],
            'education': ['educacion', 'formacion', 'education', 'estudios', 'titulacion', 'titulaciones'],
            'skills': ['habilidades', 'competencias', 'aptitudes', 'skills', 'conocimientos',
                       'idiomas', 'languages'],
            'projects': ['proyectos', 'projects'],
            'certifications': ['certificaciones', 'certificados', 'certifications', 'cursos', 'courses'],
        }
        # En inglés, la palabra clave va al final: "Side Projects"
        self.title_ends = {
            'experience': 'experience', 'education': 'education', 'skills': 'skills',
            'projects': 'projects', 'certifications': 'certifications',
        }
        # Palabras que acompañan a un título sin cambiar su sección
        self.title_words = set(
            'y e de del en la las el los mi mis and of my the a i o '
            'profesional profesionales professional personal personales tecnico tecnica tecnicos '
            'tecnicas technical digitales informaticas informaticos clave key core soft hard '
            'principales relevante relevantes relevant destacados destacadas selected adicional '
            'additional complementaria complementarios reglada otros otras other datos '
            'area areas vida actividad situacion anterior anteriores previa previas background '
            'otra otro nivel realizados realizadas freelance qualifications '
            'premios reconocimientos awards recognitions'.split())

    def parse_cv(self, file_path: str, file_type: str) -> Dict:
        """Parsea CV según el tipo de archivo.

        Lanza CVReadError, con un mensaje para el usuario, si no se puede leer.
        """
        file_type = file_type.lower()
        if file_type == 'pdf':
            raw_text = self._extract_pdf_text(file_path)
            hint = "Puede ser un PDF escaneado (una imagen): usa un PDF con texto seleccionable o un DOCX."
        elif file_type == 'docx':
            raw_text = self._extract_docx_text(file_path)
            hint = "Si el contenido está en imágenes o cuadros de texto, pásalo a texto normal."
        elif file_type == 'txt':
            raw_text = self._extract_txt_text(file_path)
            hint = "Comprueba que has elegido el archivo correcto."
        elif file_type == 'doc':
            raise CVReadError("El formato .doc antiguo de Word no se puede leer. "
                              "Ábrelo y guárdalo como DOCX o PDF.")
        else:
            raise CVReadError("Tipo de archivo no soportado. Sube el CV en PDF, DOCX o TXT.")

        # "(cid:12)" es lo que devuelve un PDF cuyas letras no se pueden descifrar
        readable = re.sub(r'\(cid:\d+\)|\s', '', raw_text)
        if len(readable) < MIN_CV_CHARS:
            raise CVReadError(f"El CV no contiene texto suficiente para analizarlo. {hint}")

        # La limpieza de PDF descarta líneas: vale para estructurar, no como texto original
        text = self._clean_pdf_text(raw_text) if file_type == 'pdf' else raw_text
        cv = self._structure_cv_content(text)
        cv['raw_text'] = raw_text
        return cv

    def _extract_txt_text(self, file_path: str) -> str:
        """Lee un TXT en UTF-8 (con o sin BOM), en UTF-16 con BOM o en cp1252"""
        try:
            with open(file_path, 'rb') as f:
                data = f.read()
        except OSError as e:
            log_exception_without_content(logger, "Error leyendo TXT", e)
            raise CVReadError("No se ha podido abrir el archivo TXT. Vuelve a subirlo.") from None
        encodings = ['utf-16'] if data.startswith((b'\xff\xfe', b'\xfe\xff')) else ['utf-8-sig', 'cp1252']
        for encoding in encodings:
            try:
                text = data.decode(encoding)
            except UnicodeDecodeError:
                continue
            if '\x00' not in text:
                return text.replace('\r\n', '\n').replace('\r', '\n')
        raise CVReadError("El archivo TXT no contiene texto legible. Guárdalo de nuevo en UTF-8.")

    def _extract_pdf_text(self, file_path: str) -> str:
        """Extrae el texto de un PDF tal cual, sin limpiarlo"""
        def with_pdfplumber() -> str:
            # Mejor para layouts complejos
            with pdfplumber.open(file_path) as pdf:
                return '\n'.join(page.extract_text(layout=False) or '' for page in pdf.pages)

        def with_pypdf2() -> str:
            with open(file_path, 'rb') as file:
                return '\n'.join(page.extract_text() or '' for page in PyPDF2.PdfReader(file).pages)

        opened = False
        for extract in (with_pdfplumber, with_pypdf2):
            try:
                text = extract()
            except Exception as e:
                log_exception_without_content(logger, f"Error extrayendo PDF ({extract.__name__})", e)
                continue
            opened = True
            if text.strip():
                return text
        if not opened:
            raise CVReadError("No se ha podido abrir el PDF: puede estar dañado o protegido con contraseña.")
        return ''

    def _extract_text_with_columns(self, words: list, page_width: float) -> str:
        """Extrae texto respetando columnas del PDF"""
        if not words:
            return ""
        
        # Detectar puntos de división de columnas basado en x0
        # Usar 40% - 60% como zona de transición en lugar del punto medio exacto
        left_boundary = page_width * 0.4
        right_boundary = page_width * 0.6
        
        left_words = [w for w in words if w['x0'] < left_boundary]
        middle_words = [w for w in words if left_boundary <= w['x0'] < right_boundary]
        right_words = [w for w in words if w['x0'] >= right_boundary]
        
        # Combinar middle_words con la columna más cercana basándose en proximidad
        for word in middle_words:
            if abs(word['x0'] - left_boundary) < abs(word['x0'] - right_boundary):
                left_words.append(word)
            else:
                right_words.append(word)
        
        # Ordenar cada columna por posición vertical y horizontal
        left_words.sort(key=lambda w: (round(w['top'] / 2) * 2, w['x0']))
        right_words.sort(key=lambda w: (round(w['top'] / 2) * 2, w['x0']))
        
        # Convertir palabras a líneas de texto
        def words_to_lines(words_list):
            if not words_list:
                return []
            
            lines = []
            current_line = []
            current_top = round(words_list[0]['top'] / 2) * 2 if words_list else None
            
            for word in words_list:
                top_group = round(word['top'] / 2) * 2
                
                # Misma línea si están en el mismo grupo vertical (tolerancia 5 puntos)
                if current_top is not None and abs(top_group - current_top) < 5:
                    current_line.append(word['text'])
                else:
                    if current_line:
                        lines.append(' '.join(current_line))
                    current_line = [word['text']]
                    current_top = top_group
            
            if current_line:
                lines.append(' '.join(current_line))
            
            return lines
        
        left_lines = words_to_lines(left_words)
        right_lines = words_to_lines(right_words)
        
        # Combinar: primero columna izquierda, luego derecha (con separador)
        all_lines = left_lines + [''] + right_lines
        
        return '\n'.join(all_lines)
    
    def _clean_pdf_text(self, text: str) -> str:
        """Limpia y normaliza texto extraído de PDF"""
        # Primero, separar secciones que están pegadas (problema común en PDFs con columnas)
        text = self._separate_sections(text)
        
        lines = text.split('\n')
        cleaned_lines = []
        skip_next = set()  # Índices a saltar
        
        for i, line in enumerate(lines):
            if i in skip_next:
                continue
                
            line = line.strip()
            if not line:
                cleaned_lines.append('')
                continue
            
            combined_line = line
            
            # Intentar unir con líneas siguientes si están cortadas
            j = i + 1
            while j < len(lines) and j < i + 3:  # Máximo 3 líneas siguientes
                next_line = lines[j].strip()
                
                if not next_line:
                    break
                
                # Unir si:
                # 1. La línea actual termina en minúscula o coma
                # 2. La siguiente empieza en minúscula
                # 3. Ambas son cortas (< 70 caracteres)
                # 4. La actual no es un título de sección
                should_merge = (
                    len(combined_line) < 70 and len(next_line) < 70
                    and (combined_line[-1].islower() or combined_line[-1] == ',')
                    and next_line[0].islower()
                    and not self._detect_section(combined_line)
                )
                
                if should_merge:
                    combined_line += ' ' + next_line
                    skip_next.add(j)
                    j += 1
                else:
                    break
            
            cleaned_lines.append(combined_line)
        
        # Filtrar líneas vacías duplicadas
        result_lines = []
        prev_empty = False
        for line in cleaned_lines:
            # Filtrar líneas basura
            if re.match(r'^De\s+DE\s+', line, re.IGNORECASE):
                continue
            if re.match(r'^[A-ZÁÉÍÓÚÑ]{2,}\s+[A-ZÁÉÍÓÚÑ]{2,}\s+[A-ZÁÉÍÓÚÑ]{2,}', line) and len(line.split()) > 5:
                # Múltiples palabras en mayúsculas seguidas = probablemente basura
                continue
            
            if not line:
                if not prev_empty:
                    result_lines.append(line)
                prev_empty = True
            else:
                result_lines.append(line)
                prev_empty = False
        
        return '\n'.join(result_lines)
    
    def _separate_sections(self, text: str) -> str:
        """Separa secciones que están pegadas en el texto"""
        # Palabras clave de secciones en mayúsculas
        section_keywords = [
            'EXPERIENCIA PROFESIONAL', 'EXPERIENCIA LABORAL', 'EXPERIENCIA',
            'FORMACIÓN Y EDUCACIÓN', 'FORMACIÓN ACADÉMICA', 'FORMACIÓN', 'EDUCACIÓN',
            'COMPETENCIAS PROFESIONALES', 'COMPETENCIAS TÉCNICAS', 'COMPETENCIAS', 'HABILIDADES',
            'CONTACTO', 'DATOS DE CONTACTO',
            'IDIOMAS', 'LANGUAGES',
            'SOBRE MÍ', 'PERFIL PROFESIONAL', 'PERFIL', 'PROFILE',
            'LOGROS', 'PROYECTOS', 'CERTIFICACIONES'
        ]
        
        # Ordenar por longitud (más largos primero) para evitar reemplazos parciales
        section_keywords.sort(key=len, reverse=True)
        
        # Separar secciones pegadas
        for keyword in section_keywords:
            # Si encuentra la keyword pegada con texto antes, separarla
            # Patrón 1: texto minúscula + KEYWORD
            text = re.sub(rf'([a-záéíóúñ.,;:])\s*{keyword}', rf'\1\n\n{keyword}', text)
            # Patrón 2: KEYWORD + otra KEYWORD (sin partir "EXPERIENCIA LABORAL")
            text = re.sub(
                rf'{keyword}\s+(?!PROFESIONAL|LABORAL|ACADÉMICA|TÉCNICAS|PERSONAL)([A-ZÁÉÍÓÚÑ]{{3,}})',
                rf'{keyword}\n\n\1', text)
        
        # Filtrar líneas basura comunes en PDFs mal extraídos
        lines = text.split('\n')
        cleaned_lines = []
        for line in lines:
            # Ignorar líneas que son claramente basura (mezcla de títulos)
            if re.match(r'^De\s+DE\s+', line, re.IGNORECASE):
                continue
            if re.match(r'^[A-ZÁÉÍÓÚÑ]{2,}\s+[A-ZÁÉÍÓÚÑ]{2,}\s+[A-ZÁÉÍÓÚÑ]{2,}', line) and len(line.split()) > 5:
                # Múltiples palabras en mayúsculas seguidas = probablemente basura
                continue
            cleaned_lines.append(line)
        
        return '\n'.join(cleaned_lines)
    
    def _extract_docx_text(self, file_path: str) -> str:
        """Extrae el texto de un DOCX: encabezados de página, párrafos y tablas, en su orden"""
        try:
            doc = Document(file_path)
            lines = []
            for section in doc.sections:
                headers = [section.header]
                if section.different_first_page_header_footer:
                    headers.insert(0, section.first_page_header)
                for header in headers:
                    if not header.is_linked_to_previous:
                        # Cada sección puede repetir el mismo encabezado
                        lines.extend(line for line in self._docx_lines(header) if line not in lines)
            lines.extend(self._docx_lines(doc))
        except Exception as e:
            log_exception_without_content(logger, "Error extrayendo DOCX", e)
            raise CVReadError("No se ha podido abrir el DOCX: puede estar dañado, protegido o no ser un "
                              "documento de Word. Ábrelo y guárdalo de nuevo como DOCX o PDF.") from None
        return '\n'.join(lines)

    def _docx_lines(self, container) -> List[str]:
        """Texto de un documento, encabezado o celda, incluidas las tablas anidadas"""
        lines = []
        for block in container.iter_inner_content():
            if not isinstance(block, Table):
                lines.append(block.text)
                continue
            seen = []  # python-docx devuelve una celda combinada una vez por cada hueco que ocupa
            for row in block.rows:
                for cell in row.cells:
                    if not any(cell._tc is tc for tc in seen):
                        seen.append(cell._tc)
                        lines.extend(line for line in self._docx_lines(cell) if line.strip())
        return lines
    
    def _structure_cv_content(self, text: str) -> Dict:
        """Estructura el contenido del CV en secciones"""
        original_text = text
        # Cada grupo de espacios, a uno solo (o a un tabulador, que separa datos). Con miles
        # seguidos, las expresiones regulares de este parser tardarían minutos
        text = re.sub(r'[^\S\n]+', lambda m: '\t' if '\t' in m.group() else ' ', text)
        lines = text.split('\n')
        structured_cv = {
            'personal_info': {},
            'summary': '',
            'experience': [],
            'education': [],
            'skills': {'technical': [], 'other': []},
            'projects': [],
            'certifications': [],
            'raw_text': original_text
        }
        
        current_section = None
        current_content = []
        header_lines = []  # Lo que hay antes de la primera sección y en la de contacto
        
        for i, line in enumerate(lines + [None]):  # None cierra la última sección
            line = line.strip() if line is not None else None
            if line == '':
                continue
            
            section = None
            if line is not None:
                section = self._section_in_context(
                    line, current_section,
                    previous=lines[i - 1].strip() if i else '',
                    following=lines[i + 1].strip() if i + 1 < len(lines) else '')
            inline_content = []
            if line and not section and current_section != 'experience':
                # "Idiomas: Inglés, Francés": título y contenido en la misma línea
                title, _, rest = line.partition(':')
                if rest.strip():
                    section = self._section_in_context(title, current_section)
                    inline_content = [rest.strip()]
            if section or line is None:
                # Guardar contenido de sección anterior
                if current_section in (None, 'contact'):
                    header_lines.extend(current_content[:15])
                elif current_content:
                    self._add_content_to_section(
                        structured_cv, current_section, current_content
                    )
                
                current_section = section
                current_content = inline_content
            else:
                current_content.append(line)
        
        # Extraer información personal del inicio (más líneas para layout de 2 columnas)
        structured_cv['personal_info'] = self._extract_personal_info(lines[:50], text, header_lines)
        
        return structured_cv
    
    def _detect_section(self, line: str) -> Optional[str]:
        """Detecta si una línea es un encabezado de sección"""
        return self._detect_known_title(line) or self._detect_open_title(line)

    def _section_in_context(self, line: str, current: Optional[str],
                            previous: str = '', following: str = '') -> Optional[str]:
        """Como _detect_section, descartando los falsos títulos que delatan las líneas vecinas"""
        section = self._detect_known_title(line)
        if section:
            # "- Responsable de la / formación académica": continuación de una línea cortada
            words = re.findall(r'\w+', _plain(previous))
            wrapped = line[:1].islower() and (
                previous.endswith(',') or bool(words) and words[-1] in _CONNECTORS)
            return None if wrapped else section
        
        section = self._detect_open_title(line)
        # En minúscula suele ser una frase cortada: solo vale tras una línea en blanco
        if line[:1].islower() and previous:
            return None
        # "Formación Profesional Informática" dentro de Formación es contenido, no otro título
        if section == current and section != 'experience':
            return None
        # "Experiencia docente / en centros públicos": la frase sigue en la línea siguiente
        if line[:1].isupper() and following[:1].islower():
            return None
        return section

    def _detect_open_title(self, line: str) -> Optional[str]:
        """Título corto que empieza por una palabra de sección, aunque las demás no se conozcan.

        "Experiencia en consultoría" sí; "Formación de nuevos empleados" no.
        """
        line = line.strip()
        if len(line) > 60 or _BULLET_RE.match(line):
            return None
        title = re.sub(r'\([^()]*\)', ' ', line).strip().rstrip(':').strip()
        if not title or not title[0].isalpha() or re.search(r'[.,;:|@]', title):
            return None
        
        words = re.findall(r'\w+', _plain(title))
        if len(words) > 5 or words[-1] in _CONNECTORS:
            return None
        rest = words[1:]
        if any(word in _NOT_IN_TITLE or re.search(r'(?:ando|iendo|yendo)$', word) for word in rest):
            return None
        
        for section, starts in self.title_starts.items():
            # Con "de" suele ser una tarea: "Proyectos de migración", "Formación de equipos"
            if words[0] in starts and (section in ('skills', 'experience') or not {'de', 'of'} & set(rest)):
                return section
        
        # "Customer Experience" es una especialidad, y "Managed projects", una tarea
        if len(words) not in (2, 3) or {'customer', 'user', 'client', 'employee'} & set(words):
            return None
        if re.search(r'ed$', words[0]) or (words[-1] == 'projects' and re.search(r'ing$', words[0])):
            return None
        return next((s for s, end in self.title_ends.items() if words[-1] == end), None)

    def _detect_known_title(self, line: str) -> Optional[str]:
        """Título formado solo por palabras propias de un título: "Experiencia laboral" sí,
        "Diseñé herramientas de trabajo interno" no.
        """
        line = line.strip()
        if len(line) > 60 or _BULLET_RE.match(line):
            return None
        
        title = re.sub(r'^[\W\d_]+|[\W_]+$', '', line)
        if not title:
            return None
        
        words = re.findall(r'\w+', _plain(title))
        if len(words) > 5:
            return None
        phrase = ' '.join(words)
        
        for sections in (self.sections, self.weak_sections):
            # Si hay varias ("Educación y certificaciones"), manda la primera
            found = [
                (match.start(), section)
                for section, keywords in sections.items()
                for match in re.finditer(rf"\b(?:{'|'.join(keywords)})\b", phrase)
            ]
            if found:
                known = set(self.title_words)
                for group in (self.sections, self.weak_sections):
                    for keywords in group.values():
                        known.update(word for keyword in keywords for word in keyword.split())
                return min(found)[1] if set(words) <= known else None
        
        return None
    
    def _add_content_to_section(self, cv: Dict, section: str, content: List[str]):
        """Añade contenido a una sección del CV"""
        if section == 'experience':
            cv['experience'].extend(self._parse_experience(content))
        elif section == 'education':
            cv['education'].extend(self._parse_education(content))
        elif section == 'skills':
            parsed_skills = self._parse_skills(content)
            cv['skills']['technical'].extend(parsed_skills['technical'])
            cv['skills']['other'].extend(parsed_skills['other'])
        elif section == 'projects':
            cv['projects'].extend(self._parse_projects(content))
        elif section == 'summary':
            cv['summary'] = ' '.join([cv['summary'], *content]).strip()
        elif section == 'certifications':
            cv['certifications'].extend(_BULLET_RE.sub('', line) for line in content)
    
    def _parse_experience(self, content: List[str]) -> List[Dict]:
        """Parsea la sección de experiencia.

        Cada empleo se reconoce por su línea de fechas. Título y empresa pueden ir antes, en esa
        misma línea o después; el primer empleo indica cuántas líneas van antes en los demás.
        """
        experiences = []
        job = None
        pending = []  # Líneas aún sin asignar: descripción de este empleo o cabecera del siguiente
        lines_before_date = None

        def close_job():
            if job is None:
                return
            job['description'].extend(pending)
            if not job['company']:
                # "Analista - Beta SA (2019 - 2022)"
                parts = re.split(r'\s+[-–—]\s+', job['title'], maxsplit=1)
                if len(parts) == 2:
                    job['title'], job['company'] = parts
            if job['title'] or job['company']:
                experiences.append(job)

        lines = [line.strip() for line in content if re.search(r'\w', line)]
        for i, line in enumerate(lines):
            text = _BULLET_RE.sub('', line)
            is_bullet = text != line
            period = _PERIOD_RE.search(text)
            inline = self._text_around_period(text, period) if period else ''
            # Las fechas dentro de una viñeta o de una frase no abren un empleo
            if period and ((is_bullet and job and inline) or len(inline) > 100):
                period = None

            if period:
                if lines_before_date is None:
                    lines_before_date = min(len(pending), 2)
                next_is_text = (i + 1 < len(lines) and not _BULLET_RE.match(lines[i + 1])
                                and not _PERIOD_RE.search(lines[i + 1]))
                count = min(lines_before_date, len(pending))
                if not count and not inline and not next_is_text:
                    # Fechas solas y sin texto detrás: la cabecera solo puede ser lo anterior
                    while count < min(2, len(pending)) and self._looks_like_heading(pending[-1 - count]):
                        count += 1
                heading = pending[len(pending) - count:]
                del pending[len(pending) - count:]

                if job and not job['period'] and not heading and not inline:
                    job['period'] = period.group(1)
                    continue

                location = ''
                if inline and (len(heading) == 2 or (',' in inline and not heading and next_is_text)):
                    location = inline  # "Madrid, España 2019 - 2022"
                elif inline:
                    heading.append(inline)

                close_job()
                pending.clear()
                job = self._new_job(heading, period.group(1), location)
            elif is_bullet:
                if job is None:
                    # Empleo sin fechas
                    job = self._new_job(pending[:2])
                    del pending[:2]
                job['description'].extend(pending)
                pending.clear()
                job['description'].append(text)
            elif job is None:
                pending.append(text)
            elif text[0].islower() and (pending or job['description']):
                # Continuación de una línea cortada
                target = pending if pending else job['description']
                target[-1] += ' ' + text
            elif not pending and not job['description'] and self._looks_like_heading(text) and (
                    not job['title'] or not job['company']):
                self._fill_heading(job, [text])
            else:
                pending.append(text)

        if job is None and pending:
            job = self._new_job(pending[:2])
            del pending[:2]
        close_job()
        
        return experiences

    @staticmethod
    def _text_around_period(text: str, period: re.Match) -> str:
        """Texto que comparte línea con las fechas, sin duración, etiquetas ni signos sueltos"""
        parts = []
        for part in (text[:period.start()], text[period.end():]):
            part = _DURATION_RE.sub(' ', part)
            part = re.sub(r'\b(?:desde|from|per[ií]odo|fechas?|dates?)\s*:?\s*$', '', part, flags=re.IGNORECASE)
            part = part.strip(' \t|,;:·•–—-/').strip()
            # Paréntesis que solo rodeaban las fechas
            if part.count('(') != part.count(')'):
                part = part.strip('() ,|·–—-')
            if re.search(r'\w{2}', part):
                parts.append(part)
        return ' | '.join(parts)

    @staticmethod
    def _looks_like_heading(text: str) -> bool:
        """True si la línea puede ser un título o una empresa, y no una descripción"""
        descriptive = ('realización', 'desarrollo', 'implementación', 'atención', 'orientación', 'venta', 'gestión')
        return (len(text) <= 80 and ': ' not in text and not text.lower().startswith(descriptive)
                and not re.search(r'[a-záéíóúñ]{3}\.$', text))

    def _new_job(self, heading: List[str], period: str = '', location: str = '') -> Dict:
        job = {'period': period, 'title': '', 'company': '', 'description': [], 'location': location}
        self._fill_heading(job, heading)
        return job

    @staticmethod
    def _fill_heading(job: Dict, heading: List[str]) -> None:
        """Reparte la cabecera de un empleo entre título, empresa y ubicación, en ese orden"""
        for line in heading:
            for part in re.split(r'\s*\|\s*|\s+[·•@]\s+', line):
                field = next((f for f in ('title', 'company', 'location') if not job[f]), None)
                if not part:
                    continue
                if field:
                    job[field] = part
                else:
                    job['description'].append(part)
    
    def _parse_education(self, content: List[str]) -> List[Dict]:
        """Parsea sección de educación"""
        education = []
        current_degree = {}
        
        for line in content:
            line = line.strip()
            if len(line) < 5:
                continue
            
            # Detectar fechas de estudio
            date_patterns = [
                r'(\d{4}/\d{4})',
                r'(\d{4}\s*[-–]\s*\d{4})',
                r'(\d{4})',
            ]
            
            has_date = False
            for pattern in date_patterns:
                if re.search(pattern, line):
                    has_date = True
                    break
            
            # Si tiene fecha, es probablemente el período de estudios
            if has_date:
                # Guardar el grado anterior si existe
                if current_degree:
                    education.append(current_degree)
                
                current_degree = {
                    'degree': line,
                    'institution': '',
                    'period': ''
                }
            # Si no tiene fecha y tenemos un grado actual, es probablemente la institución o título
            elif current_degree:
                # Si no tenemos institución, añadir como institución
                if not current_degree.get('institution'):
                    current_degree['institution'] = line
                else:
                    # Si ya tenemos institución, añadir al título
                    if current_degree['degree']:
                        current_degree['degree'] += ' - ' + line
                    else:
                        current_degree['degree'] = line
            else:
                # Si no hay grado actual, crear uno nuevo
                current_degree = {
                    'degree': line,
                    'institution': '',
                    'period': ''
                }
        
        # No olvidar el último grado
        if current_degree:
            education.append(current_degree)
        
        return education
    
    def _parse_skills(self, content: List[str]) -> Dict:
        """Parsea sección de habilidades"""
        technical_skills = []
        other_skills = []
        
        for line in content:
            # Ignorar líneas que parecen ser de formación académica
            if _STUDIES_RE.search(line):
                continue
            
            # Ignorar líneas con fechas (probablemente de formación)
            if re.search(r'\d{4}[/-]\d{4}', line) or re.search(r'\d{4}\s*[-–]', line):
                continue
            
            line = _BULLET_RE.sub('', line)
            # "Lenguajes: Python, Go" → quitar la etiqueta; "Inglés: C1" se queda entero
            label = re.match(r'^[^:,]{2,40}:\s+(?=[^:]*[,;|•·][^:]*$)', line)
            if label:
                line = line[label.end():]
            
            # Separadores fuera de paréntesis. El guion solo separa si va entre espacios:
            # "scikit-learn" y "CI/CD" son una sola skill
            line_skills = re.split(r'(?:[,;|•·]|\s[-–—]\s)(?![^()]*\))', line)
            for skill in line_skills:
                skill = skill.strip()
                if skill.endswith('.'):
                    skill = skill[:-1]
                # Sin mínimo de longitud: "R", "C" y "Go" son skills
                if re.search(r'\w', skill) and len(skill) < 50:  # Evitar textos muy largos
                    # Clasificar skills técnicas vs otras
                    if any(tech in skill.lower() for tech in ['python', 'sql', 'excel', 'tableau', 'power', 'data', 'analytics', 'bi', 'etl', 'api']):
                        technical_skills.append(skill)
                    else:
                        other_skills.append(skill)
        
        return {
            'technical': technical_skills,
            'other': other_skills
        }
    
    def _parse_projects(self, content: List[str]) -> List[Dict]:
        """Parsea sección de proyectos"""
        projects = []
        current_project = {}
        
        for line in content:
            if line.isupper() or (line and line[0].isupper() and len(line) < 100):
                if current_project:
                    projects.append(current_project)
                current_project = {
                    'name': line,
                    'description': []
                }
            else:
                if 'description' not in current_project:
                    current_project['description'] = []
                current_project['description'].append(line)
        
        if current_project:
            projects.append(current_project)
        
        return projects
    
    def _extract_personal_info(self, lines: List[str], full_raw_text: str = None,
                               header_lines: Optional[List[str]] = None) -> Dict:
        """Extrae información personal del inicio del CV"""
        info = {}
        header_text = '\n'.join(lines)
        # Usar el texto completo del CV para buscar teléfono/email por si están en columna derecha
        full_text = full_raw_text if full_raw_text else header_text
        
        # Buscar email
        email_match = re.search(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b', full_text)
        if email_match:
            info['email'] = email_match.group()
        
        # Buscar teléfono: primero por etiqueta (más fiable), luego por patrón
        labeled_phone = re.search(
            r'(?:tel(?:é|e)fono|tel|phone|m(?:ó|o)vil|mobile|cel(?:ular)?)[:.\s]+([+]?[\d][\d\s.()\-]{7,20})',
            full_text, re.IGNORECASE
        )
        if labeled_phone:
            phone_raw = labeled_phone.group(1).strip()
            # Limpiar caracteres que no sean dígitos, +, espacios o guiones
            info['phone'] = re.sub(r'[^\d+\s()\-]', '', phone_raw).strip()[:20]
        else:
            # Fallback: buscar por patrones de número (incluye formatos españoles)
            phone_patterns = [
                r'\+34[\s.-]?[67]\d{2}[\s.-]?\d{3}[\s.-]?\d{3}',  # Móvil español con +34
                r'\b[67]\d{2}[\s.-]?\d{3}[\s.-]?\d{3}\b',           # Móvil español sin prefijo
                r'\b9\d{2}[\s.-]?\d{3}[\s.-]?\d{3}\b',              # Fijo español
                r'(\+\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{3,4}',  # Internacional
                r'\d{3}[\s]\d{3}[\s]\d{3}',
                r'\d{9}'
            ]
            for pattern in phone_patterns:
                phone_match = re.search(pattern, full_text)
                if phone_match:
                    info['phone'] = phone_match.group().strip()
                    break
        
        # Buscar nombre (líneas con mayúsculas y formato de nombre)
        for i, line in enumerate(lines[:25]):
            line = line.strip()
            # Nombre suele tener mayúsculas y 2-4 palabras
            if 'name' not in info and 5 < len(line) < 60:
                words = line.split()
                if len(words) >= 2 and any(w[0].isupper() for w in words if w):
                    # Verificar que no sea email, teléfono u otra cosa
                    if '@' not in line and not re.search(r'\d{3}', line):
                        # Si el nombre parece incompleto, buscar en la siguiente línea
                        if len(words) == 2 and i < len(lines) - 1:
                            next_line = lines[i + 1].strip()
                            next_words = next_line.split()
                            # Si la siguiente línea tiene 1-2 palabras con mayúsculas, probablemente es parte del nombre
                            if len(next_words) <= 2 and next_words and next_words[0][0].isupper():
                                if '@' not in next_line and not re.search(r'\d{3}', next_line):
                                    info['name'] = line + ' ' + next_line
                                    break
                        info['name'] = line
                        break
        
        # La ubicación se busca solo en la cabecera y en la sección de contacto
        location = self._find_location(header_lines if header_lines is not None else lines[:15])
        if location:
            info['location'] = location
        
        return info

    @staticmethod
    def _find_location(lines: List[str]) -> Optional[str]:
        """Ubicación con etiqueta ("Ubicación: ..."), dirección o lugar conocido"""
        for line in lines:
            for segment in re.split(r'\s*[|•·\t]\s*|\s+[-–—]\s+', line):
                label, colon, value = segment.partition(':')
                if colon:
                    if re.fullmatch(r'(?:ubicacion|direccion|domicilio|residencia|ciudad|localidad|'
                                    r'location|address|city)', _plain(label).strip()) and value.strip():
                        return value.strip()
                    continue  # "Stack: React, Angular"
                if '@' in segment:
                    continue
                if re.match(r'C\.\s*\D+\d+', segment):  # C. Nombre, número
                    return segment.strip()
                # Alguna de las partes debe ser un lugar conocido, con o sin código postal
                parts = [re.sub(r'[\d\s]+', ' ', part).strip() for part in re.split(r'[,()]', _plain(segment))]
                if any(part in _PLACES for part in parts):
                    return segment.strip()
        return None
