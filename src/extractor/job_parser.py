import re
from typing import Dict, List, Optional
from pydantic import BaseModel, Field
from config.settings import settings

# Importar cliente LM Studio
try:
    from src.llm.lmstudio_client import lmstudio_client
except ImportError:
    lmstudio_client = None


class JobOffer(BaseModel):
    """Modelo para una oferta de trabajo"""
    title: Optional[str] = Field(None, description="Título del puesto")
    seniority: Optional[str] = Field(None, description="Nivel de seniority")
    location: Optional[str] = Field(None, description="Ubicación del trabajo")
    salary_range: Optional[str] = Field(None, description="Rango salarial")
    must_have: List[str] = Field(default_factory=list, description="Requisitos obligatorios")
    nice_to_have: List[str] = Field(default_factory=list, description="Requisitos deseables")
    years_experience: Optional[str] = Field(None, description="Años de experiencia requeridos")
    education: Optional[str] = Field(None, description="Educación requerida")
    raw_text: str = Field(..., description="Texto original de la oferta")
    description: str = Field(..., description="Descripción de la oferta")


class JobParser:
    """Parser para extraer información estructurada de ofertas de trabajo"""
    
    def __init__(self):
        """Inicializar el parser"""
        import logging
        self.logger = logging.getLogger(__name__)
    
    def extract_job_data(self, job_text: str) -> Dict:
        """Extrae información estructurada de una oferta de trabajo"""
        # Validar entrada
        if not job_text or not isinstance(job_text, str):
            job_text = ""
            
        # Limpiar texto
        cleaned_text = self._clean_job_text(job_text)
        
        # 1. Intentar con LM Studio si está configurado y disponible
        if settings.use_lmstudio and lmstudio_client and lmstudio_client.available:
            try:
                self.logger.info("Usando LM Studio para extraer información...")
                result = lmstudio_client.extract_job_info(cleaned_text)
                if result:
                    result['raw_text'] = cleaned_text
                    result['source'] = 'lmstudio'
                    # Post-procesar para completar campos null
                    result = self._post_process_extraction(result, cleaned_text)
                    self.logger.info("Extracción exitosa con LM Studio")
                    return result
                else:
                    self.logger.warning("LM Studio no pudo extraer información, usando fallback")
            except Exception as e:
                self.logger.error(f"Error con LM Studio: {e}")
        
        # 2. Usar extracción basada en reglas como fallback
        self.logger.info("Usando extracción basada en reglas...")
        result = self._extract_with_rules(cleaned_text)
        result['source'] = 'rules'
        return result
    
    def _post_process_extraction(self, result: Dict, original_text: str) -> Dict:
        """Post-procesa la extracción para completar campos null con lógica"""
        
        # 1. Inferir seniority desde años de experiencia si está null
        if not result.get('seniority') and result.get('years_experience'):
            years_str = str(result['years_experience'])
            try:
                # Extraer el número de años (puede ser "2", "2-3", "2 años", etc.)
                import re
                years_match = re.search(r'(\d+)', years_str)
                if years_match:
                    years = int(years_match.group(1))
                    if years >= 7:
                        result['seniority'] = 'senior'
                        self.logger.info(f"Seniority inferido: senior (desde {years} años)")
                    elif years >= 3:
                        result['seniority'] = 'mid'
                        self.logger.info(f"Seniority inferido: mid (desde {years} años)")
                    elif years >= 0:
                        result['seniority'] = 'junior'
                        self.logger.info(f"Seniority inferido: junior (desde {years} años)")
            except Exception as e:
                self.logger.debug(f"No se pudo inferir seniority desde años: {e}")
        
        # 2. Si seniority aún es null, intentar detectarlo del texto original
        if not result.get('seniority'):
            seniority = self._extract_seniority(original_text.lower())
            if seniority:
                result['seniority'] = seniority
                self.logger.info(f"Seniority detectado del texto: {seniority}")
        
        # 3. Si education es null, intentar detectarla
        if not result.get('education'):
            education = self._extract_education(original_text.lower())
            if education:
                result['education'] = education
                self.logger.info(f"Educación detectada: {education}")
        
        return result
    
    def _extract_with_rules(self, job_text: str) -> Dict:
        """Extrae información usando reglas y expresiones regulares"""
        # Validar que job_text no sea None o vacío
        if not job_text or not isinstance(job_text, str):
            job_text = ""
            
        job_text_lower = job_text.lower()
        
        # Extraer información básica
        title = self._extract_title(job_text)
        # El nivel indicado en el título ("Data Scientist (Mid)") manda sobre el resto del texto
        seniority = self._extract_seniority(title.lower()) if title else None
        if not seniority:
            seniority = self._extract_seniority(job_text_lower)
        location = self._extract_location(job_text)
        salary_range = self._extract_salary(job_text)
        years_experience = self._extract_years_experience(job_text_lower)
        education = self._extract_education(job_text_lower)
        
        # Extraer requisitos
        must_have, nice_to_have = self._extract_requirements(job_text)
        
        return {
            "title": title,
            "seniority": seniority,
            "location": location,
            "salary_range": salary_range,
            "must_have": must_have,
            "nice_to_have": nice_to_have,
            "years_experience": years_experience,
            "education": education,
            "raw_text": job_text,
            "description": job_text[:1000] + "..." if len(job_text) > 1000 else job_text
        }
    
    def _clean_job_text(self, text: str) -> str:
        """Limpia el texto de la oferta"""
        # Validar entrada
        if not text or not isinstance(text, str):
            return ""
            
        # Remover URLs
        text = re.sub(r'http[s]?://(?:[a-zA-Z]|[0-9]|[$-_@.&+]|[!*\\(\\),]|(?:%[0-9a-fA-F][0-9a-fA-F]))+', '', text)

        # Remover caracteres especiales problemáticos (emojis, símbolos decorativos).
        # Se conservan viñetas, moneda y símbolos útiles en requisitos (C++, C#, CI/CD, 5+ años).
        text = re.sub(r'[^\w\s.,;:!?()\-–—€$£%+#/&•·▪▫*\'"]', '', text)

        # Normalizar espacios sin perder los saltos de línea: las reglas usan
        # las líneas para detectar el título, las secciones y las viñetas.
        text = text.replace('\r\n', '\n').replace('\r', '\n')
        text = re.sub(r'[ \t\f\v]+', ' ', text)
        text = re.sub(r' *\n *', '\n', text)
        text = re.sub(r'\n{3,}', '\n\n', text)

        return text.strip()
    
    def _extract_title(self, text: str) -> Optional[str]:
        """Extrae el título del puesto"""
        if not text or not isinstance(text, str):
            return None
        
        # Patrones mejorados para títulos
        title_patterns = [
            r'(?:puesto|posición|vacante|oferta):\s*([^\n.]+)',
            r'buscamos\s+(?:un|una|un/a)?\s*([^,]+?)(?:\s+(?:con|que|para|se))',
            r'(?:título|title|job title):\s*([^\n.]+)',
            r'^([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,4})(?:\s*[-–]|\s+en|\s+con|$)',
        ]
        
        job_keywords = [
            'analyst', 'analista', 'developer', 'desarrollador', 'engineer',
            'ingeniero', 'data', 'consultant', 'consultor', 'specialist',
            'especialista', 'técnico', 'technician', 'manager', 'director',
            'coordinator', 'coordinador', 'architect', 'arquitecto'
        ]
        
        for pattern in title_patterns:
            matches = re.findall(pattern, text, re.IGNORECASE | re.MULTILINE)
            if matches:
                title = matches[0].strip()
                title = re.sub(r'\s+', ' ', title)
                title = re.sub(r'^(?:un|una|un/a|el|la)\s+', '', title, flags=re.IGNORECASE)
                
                if (5 <= len(title) <= 70 and
                    any(keyword in title.lower() for keyword in job_keywords)):
                    # Respetar las mayúsculas originales ("Analista de Datos", no "Analista De Datos")
                    return title.title() if title.islower() else title

        # Buscar en primeras líneas
        lines = [line.strip() for line in text.split('\n')[:15] if line.strip()]
        if lines and len(lines[0]) > 80:
            # Oferta en un solo párrafo: "Data Scientist (Mid) en Madrid. Requisitos: ..."
            first = re.split(r'\.\s|:\s|\s+(?:en|in|at)\s+|\s+[-–|]\s+', lines[0], maxsplit=1)[0]
            lines.insert(0, first.strip())
        for line in lines:
            if (8 <= len(line) <= 80 and
                not any(x in line.lower() for x in ['http', '@', 'www', 'ubicación', 'salario']) and
                any(keyword in line.lower() for keyword in job_keywords)):
                # Limpiar línea: quitar notas entre paréntesis ("(Mid)", "(h/m)")
                line = re.sub(r'\s*[\[(][^\])]*[\])]', '', line)
                line = re.sub(r'^\d+[\.)\s]+', '', line)
                return line.strip(' -–:')
        
        return None
    
    def _extract_seniority(self, text: str) -> Optional[str]:
        """Extrae el nivel de seniority"""
        if not text or not isinstance(text, str):
            return None
        
        text_lower = text.lower()
        
        # Orden de prioridad (más específico primero)
        seniority_levels = [
            ('lead', ['tech lead', 'team lead', 'principal', 'architect', 'staff', 'director']),
            # "avanzado" no se usa: suele describir una habilidad ("SQL avanzado"), no el nivel del puesto
            ('senior', ['senior', 'sr.', 'sr', 'sénior', 'experto']),
            ('mid', ['mid level', 'mid-level', 'mid', 'middle', 'semi senior', 'semi-senior', 'ssr', 'intermediate']),
            ('junior', ['junior', r'jr\.', ' jr ', 'trainee', 'entry level', 'graduate', 'inicial'])
        ]
        
        # "semi senior" contiene "senior": se resuelve antes del bucle
        if re.search(r'(?<!\w)(?:semi[\s-]?senior|ssr)(?!\w)', text_lower):
            return 'mid'

        # Buscar en orden de especificidad
        for level, keywords in seniority_levels:
            for keyword in keywords:
                # Límites de palabra que también funcionan con "sr." o "semi-senior"
                if re.search(r'(?<!\w)' + re.escape(keyword) + r'(?![\w-])', text_lower):
                    return level
        
        # Inferir de años de experiencia si está disponible
        years_match = re.search(r'(\d+)\s*[-–]?\s*(\d+)?\s*años?\s*de\s*experiencia', text_lower)
        if years_match:
            min_years = int(years_match.group(1))
            if min_years >= 7:
                return 'senior'
            elif min_years >= 3:
                return 'mid'
            elif min_years >= 0:
                return 'junior'
        
        return None
    
    def _extract_location(self, text: str) -> Optional[str]:
        """Extrae la ubicación del trabajo"""
        location_patterns = [
            r'(?:ubicación|location|lugar):\s*([^.\n,]+)',
            r'oficinas?\s+(?:de|en)\s+([^.\n,]+)',
            r'(?:trabajo|position|puesto)\s+en\s+([A-Z][a-zá-ú]+(?:\s+[A-Z][a-zá-ú]+)?)',
            r'(?:based|ubicado|situado)\s+en\s+([^.\n,]+)',
        ]
        
        for pattern in location_patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            if matches:
                location = matches[0].strip()
                # Limpiar y validar
                location = re.sub(r'\s+', ' ', location)
                if 3 <= len(location) <= 50:
                    return location.title()
        
        # Ciudades españolas principales
        cities = [
            'Madrid', 'Barcelona', 'Valencia', 'Sevilla', 'Bilbao',
            'Málaga', 'A Coruña', 'Coruña', 'Zaragoza', 'Murcia',
            'Palma', 'Las Palmas', 'Alicante', 'Córdoba', 'Valladolid'
        ]
        
        # Modalidades de trabajo
        modalities = ['Remoto', 'Remote', 'Híbrido', 'Hybrid', 'Teletrabajo']
        
        text_lower = text.lower()
        for city in cities:
            if city.lower() in text_lower:
                # Verificar si hay modalidad
                for modality in modalities:
                    if modality.lower() in text_lower:
                        return f"{city} ({modality})"
                return city
        
        # Solo modalidad
        for modality in modalities:
            if modality.lower() in text_lower:
                return modality
        
        return None
    
    def _extract_salary(self, text: str) -> Optional[str]:
        """Extrae el rango salarial anual y lo devuelve como '40k-50k€' o '35k€'"""
        if not text or not isinstance(text, str):
            return None

        # Importe: 40.000 / 40,000 / 40 000 / 40000 / 40k / 40K, con moneda delante opcional ($90,000)
        amount = r'(?:[$£€]\s*)?(\d{1,3}(?:[.,\s]\d{3})+|\d{4,6}|\d{2,3}(?:[.,]\d)?\s*[kK])'
        currency = r'(?:\s*(?:€|eur(?:os)?\b|k€))?'
        separator = r'\s*(?:-|–|—|a|to|y|hasta)\s*'
        salary_words = r'(?:salario|salary|sueldo|retribuci[oó]n|banda salarial|compensaci[oó]n|brutos?|gross)'

        def to_thousands(raw: str) -> Optional[int]:
            raw = raw.strip().lower()
            try:
                if raw.endswith('k'):
                    value = float(raw[:-1].strip().replace(',', '.'))
                else:
                    value = int(re.sub(r'[.,\s]', '', raw)) / 1000
            except ValueError:
                return None
            value = int(round(value))
            # Rango razonable para un salario anual (10k-300k)
            return value if 10 <= value <= 300 else None

        def has_salary_context(start: int, end: int, matched: str) -> bool:
            window = text[max(0, start - 60):min(len(text), end + 20)].lower()
            return bool(re.search(r'€|\beur|' + salary_words, window)) or 'k' in matched.lower()

        def currency_symbol(start: int, end: int) -> str:
            """Moneda que aparece junto al importe; vacío si la oferta no la indica"""
            window = text[max(0, start - 30):min(len(text), end + 15)].lower()
            if re.search(r'€|\beur', window):
                return '€'
            if re.search(r'\$|\busd\b', window):
                return '$'
            if re.search(r'£|\bgbp\b', window):
                return '£'
            return ''

        # 1. Rangos: "40.000 - 50.000 EUR", "40.000€ - 50.000€", "40k-50k"
        for m in re.finditer(amount + currency + separator + amount + currency, text, re.IGNORECASE):
            low, high = to_thousands(m.group(1)), to_thousands(m.group(2))
            if low and high and low <= high and has_salary_context(m.start(), m.end(), m.group(0)):
                return f"{low}k-{high}k{currency_symbol(m.start(), m.end())}"

        # 2. Importe único junto a una palabra de salario: "Salario: 35.000 €"
        m = re.search(salary_words + r'[^\d\n]{0,30}' + amount, text, re.IGNORECASE)
        if m:
            value = to_thousands(m.group(1))
            if value:
                return f"{value}k{currency_symbol(m.start(1), m.end())}"

        # 3. Importe único con moneda: "35.000€", "35k€"
        for m in re.finditer(amount + r'\s*(?:€|eur(?:os)?\b)', text, re.IGNORECASE):
            value = to_thousands(m.group(1))
            if value:
                return f"{value}k€"

        return None
    
    def _extract_years_experience(self, text: str) -> Optional[str]:
        """Extrae años de experiencia"""
        years_patterns = [
            # Rangos: "3-5 años", "3 a 5 años"
            r'(\d+)\s*[-–a]\s*(\d+)\s*años',
            # Con +: "5+ años", "5 + años"
            r'(\d+)\s*\+\s*años',
            # Estándar: "5 años de experiencia"
            r'(\d+)\s*años?\s*de\s*experiencia',
            # Contexto: "experiencia de 5 años"
            r'experiencia.*?(\d+)\s*años?',
            # Mínimo: "mínimo 5 años"
            r'mínimo\s*(\d+)\s*años?',
            # Al menos: "al menos 3 años"
            r'al\s+menos\s+(\d+)\s*años?',
        ]
        
        for pattern in years_patterns:
            matches = re.findall(pattern, text)
            if matches:
                # Extraer el número y validarlo
                years_value = matches[0]
                # Si es una tupla (rango), tomar el segundo valor (máximo)
                if isinstance(years_value, tuple):
                    years_value = years_value[1] if years_value[1] else years_value[0]
                
                # Convertir a entero y validar que sea razonable (1-20 años)
                try:
                    years_int = int(years_value)
                    if 1 <= years_int <= 20:  # Rango razonable para experiencia
                        return str(years_int)
                except (ValueError, TypeError):
                    continue
        
        return None
    
    def _extract_education(self, text: str) -> Optional[str]:
        """Extrae requisitos de educación"""
        education_patterns = [
            r'(?:educación|education|formación|titulación):\s*([^\n.]+)',
            r'(?:grado|licenciatura|título)(?:\s+en|\s+de)?\s+([^\n.,]{10,60})',
            r'(?:máster|master|msc|mba)(?:\s+en)?\s+([^\n.,]{10,60})',
            r'(?:ingeniería|engineering)(?:\s+en)?\s+([^\n.,]{10,60})',
        ]
        
        for pattern in education_patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            if matches:
                education = matches[0].strip()
                education = re.sub(r'\s+', ' ', education)
                if 5 <= len(education) <= 80:
                    return education.capitalize()
        
        # Buscar keywords generales
        keywords = ['grado', 'licenciatura', 'ingeniería', 'máster', 'master', 
                   'doctorado', 'fp', 'formación profesional', 'universitario']
        
        for keyword in keywords:
            if keyword in text.lower():
                # Extraer contexto
                pattern = rf'.{{0,40}}{keyword}.{{0,60}}'
                matches = re.findall(pattern, text, re.IGNORECASE)
                if matches:
                    context = matches[0].strip()
                    context = re.sub(r'\s+', ' ', context)
                    if 10 <= len(context) <= 100:
                        return context.capitalize()
        
        return None
    
    def _extract_requirements(self, text: str) -> tuple[List[str], List[str]]:
        """Extrae requisitos must-have y nice-to-have"""
        must_have = []
        nice_to_have = []
        
        # Lista expandida de tecnologías y herramientas específicas
        technologies = [
            # Lenguajes de programación
            'python', 'java', 'javascript', 'typescript', 'react', 'angular', 'vue',
            'node.js', 'php', 'ruby', 'go', 'rust', 'kotlin', 'swift', 'c++', 'c#',
            
            # Bases de datos y Big Data
            'sql', 'mysql', 'postgresql', 'mongodb', 'redis', 'elasticsearch',
            'bigquery', 'snowflake', 'oracle', 'sqlserver', 'cassandra',
            
            # Analytics y BI
            'google analytics', 'ga4', 'power bi', 'tableau', 'looker', 'qlik',
            'adobe analytics', 'segment', 'mixpanel', 'amplitude',
            'herramientas de bi', 'business intelligence',
            
            # Cloud y DevOps
            'aws', 'azure', 'gcp', 'docker', 'kubernetes', 'terraform',
            'jenkins', 'gitlab', 'github', 'circleci', 'azure purview',
            'microsoft data quality services',
            
            # Data Science y ML
            'pandas', 'numpy', 'scikit-learn', 'tensorflow', 'pytorch',
            'spark', 'hadoop', 'airflow', 'apache beam', 'dataflow',
            'matplotlib', 'seaborn', 'plotly',
            
            # Herramientas de desarrollo y datos
            'git', 'jira', 'confluence', 'slack', 'teams', 'figma',
            'postman', 'swagger', 'api rest', 'excel', 'excel avanzado',
            'etl', 'procesos etl', 'almacenamiento',
            
            # Metodologías y conceptos
            'agile', 'scrum', 'kanban', 'devops', 'ci/cd', 'tdd',
            'data governance', 'gobierno del dato', 'calidad del dato',
            'catálogo de datos', 'glosario de negocio', 'data steward',
            'modelos de datos', 'gdpr', 'lopd'
        ]
        
        # Frases específicas de requisitos (para capturar soft skills y conceptos)
        requirement_phrases = [
            'experiencia en análisis de datos',
            'áreas relacionadas a datos',
            'gestión de información',
            'herramientas de análisis',
            'nivel de inglés',
            'inglés intermedio',
            'inglés avanzado',
            'capacidad de organización',
            'mentalidad analítica',
            'orientado al detalle',
            'actitud colaborativa',
            'identificar mejoras',
            'aportar soluciones',
            'ganas de aprender',
            'autonomía',
            'proactividad',
            'dashboards',
            'consultas sql',
            'informes ad hoc',
            'visualizaciones',
            'reporting',
            'control de calidad',
            'análisis exploratorio',
            'estadística descriptiva',
            'privacidad de datos',
            'seguridad de datos'
        ]
        
        # 1. Buscar tecnologías mencionadas (evitar duplicados)
        found_techs = set()
        text_lower_full = text.lower()
        for tech in technologies:
            positions = self._find_term_positions(text_lower_full, tech)
            if positions and tech not in found_techs:
                found_techs.add(tech)

                # Si la oferta tiene secciones ("Requisitos imprescindibles" / "Deseables"), mandan ellas.
                # Se miran todas las apariciones: "Python" en el título no la hace deseable
                # si luego aparece en los requisitos imprescindibles.
                sections = {self._section_at(text_lower_full, pos) for pos in positions}
                if 'must' in sections:
                    must_have.append(tech)
                    continue
                if 'nice' in sections:
                    nice_to_have.append(tech)
                    continue

                # Contextos que indican requisito obligatorio
                must_context = [
                    'imprescindible', 'obligatorio', 'requerido', 'necesario',
                    'must have', 'required', 'essential', 'mínimo', 'indispensable',
                    'requisitos técnicos', 'requirements', 'requisitos', 'experiencia',
                    'conocimiento', 'dominio', 'familiaridad'
                ]
                
                nice_context = [
                    'deseable', 'valorable', 'plus', 'nice to have', 'preferible',
                    'ideal', 'bonus', 'se valorará', 'appreciated', 'adicionales',
                    'extras', 'que ofrecemos', 'valorable (no necesario)', 'no necesario'
                ]
                
                # Buscar en un contexto más amplio alrededor de la tecnología
                tech_context = self._get_context_around_word(text.lower(), tech, 100)
                
                is_required = any(ctx in tech_context for ctx in must_context)
                is_nice = any(ctx in tech_context for ctx in nice_context)
                
                # Lógica mejorada para clasificar requisitos
                if 'valorable (no necesario)' in tech_context or 'no necesario' in tech_context:
                    nice_to_have.append(tech)
                elif is_nice or 'adicionales' in tech_context:
                    nice_to_have.append(tech)
                elif is_required or 'experiencia' in tech_context or 'conocimiento' in tech_context:
                    must_have.append(tech)
                else:
                    # Buscar en secciones específicas
                    if self._is_in_requirements_section(text, tech):
                        must_have.append(tech)
                    else:
                        nice_to_have.append(tech)
        
        # 1.5. Buscar frases específicas de requisitos
        text_lower = text.lower()
        for phrase in requirement_phrases:
            if phrase.lower() in text_lower:
                # Buscar contexto para determinar si es obligatorio o deseable
                phrase_context = self._get_context_around_word(text_lower, phrase, 150)
                section = self._section_at(text_lower, text_lower.find(phrase.lower()))

                # Determinar si aparece en sección de conocimientos deseables
                if section == 'must':
                    must_have.append(phrase)
                elif section == 'nice' or any(marker in phrase_context for marker in [
                    'conocimientos deseables', 'valorable', 'deseable', 
                    'plus', 'adicional', 'ideal'
                ]):
                    nice_to_have.append(phrase)
                else:
                    # Si aparece en sección de requisitos o sin marcadores específicos
                    must_have.append(phrase)
        
        # 2. Buscar requisitos en formato de lista
        bullet_requirements = self._extract_bullet_requirements(text)
        must_have.extend(bullet_requirements['must'])
        nice_to_have.extend(bullet_requirements['nice'])
        
        # 3. Buscar frases de requisitos (salvo las que ya están dentro de una viñeta)
        bullet_text = ' | '.join(bullet_requirements['must'] + bullet_requirements['nice']).lower()
        requirement_phrases = self._extract_requirement_phrases(text)
        must_have.extend(p for p in requirement_phrases['must'] if p.lower() not in bullet_text)
        nice_to_have.extend(p for p in requirement_phrases['nice'] if p.lower() not in bullet_text)

        # Limpiar y deduplicar conservando el orden (sin distinguir mayúsculas),
        # para que el recorte a 10/8 elementos sea siempre el mismo
        def _dedupe(items):
            seen, result = set(), []
            for req in items:
                if not isinstance(req, str):
                    continue
                req = req.strip().rstrip(':;,')
                key = req.lower()
                # >= 2 para no perder tecnologías cortas como "Go" o "R"
                if len(req) >= 2 and key not in seen:
                    seen.add(key)
                    result.append(req)
            return result

        must_have = _dedupe(must_have)
        nice_to_have = _dedupe(nice_to_have)

        # Remover duplicados entre must y nice (priorizar must)
        must_keys = {req.lower() for req in must_have}
        nice_to_have = [req for req in nice_to_have if req.lower() not in must_keys]
        
        # Limitar a un número razonable: max 10 must-have y 8 nice-to-have
        return must_have[:10], nice_to_have[:8]
    
    # Marcadores de sección. La sección de un término es la del marcador más cercano que lo precede.
    _MUST_MARKERS = re.compile(
        r'requisitos|requirements|imprescindible|obligatori|indispensable|must[\s-]have|'
        r'se requiere|required|qué buscamos|que buscamos|what we.re looking for',
        re.IGNORECASE)
    _NICE_MARKERS = re.compile(
        r'deseable|valorable|se valorar|nice[\s-]to[\s-]have|\bplus\b|preferible|bonus|'
        r'no necesario|ser[aá] un plus|would be a plus',
        re.IGNORECASE)
    _NEUTRAL_MARKERS = re.compile(
        r'qué ofrecemos|que ofrecemos|ofrecemos|beneficios|funciones|responsabilidades|'
        r'responsibilities|what we offer|benefits',
        re.IGNORECASE)

    def _section_at(self, text_lower: str, position: int) -> Optional[str]:
        """Devuelve 'must', 'nice' o None según la sección en la que está `position`"""
        if position is None or position < 0:
            return None
        best_pos, best_kind = -1, None
        for kind, pattern in (('must', self._MUST_MARKERS),
                              ('nice', self._NICE_MARKERS),
                              ('neutral', self._NEUTRAL_MARKERS)):
            for m in pattern.finditer(text_lower, 0, position):
                if m.end() <= position and m.start() > best_pos:
                    best_pos, best_kind = m.start(), kind
        return best_kind if best_kind in ('must', 'nice') else None

    def _find_term_positions(self, text_lower: str, term: str) -> List[int]:
        """Posiciones de `term` como palabra completa (no 'go' dentro de 'google')"""
        pattern = r'(?<![\w+#.])' + re.escape(term.lower()) + r'(?![\w+#])'
        return [m.start() for m in re.finditer(pattern, text_lower)]

    def _get_context_around_word(self, text: str, word: str, context_size: int = 50) -> str:
        """Obtiene el contexto alrededor de una palabra"""
        index = text.find(word.lower())
        if index == -1:
            return ""
        
        start = max(0, index - context_size)
        end = min(len(text), index + len(word) + context_size)
        
        return text[start:end]
    
    def _is_in_requirements_section(self, text: str, tech: str) -> bool:
        """Verifica si la tecnología está en una sección de requisitos"""
        # Dividir el texto en secciones
        sections = re.split(r'\n\s*(?:requisitos|requirements|funciones|responsibilities)', text, flags=re.IGNORECASE)
        
        if len(sections) > 1:
            requirements_section = sections[1]
            return tech.lower() in requirements_section.lower()
        
        return False
    
    def _extract_bullet_requirements(self, text: str) -> Dict[str, List[str]]:
        """Extrae requisitos en formato de lista con viñetas"""
        bullet_requirements = {'must': [], 'nice': []}
        
        # Viñetas solo al inicio de línea: "- ", "• ", "* ", "▪ ", "1. ", "1) "
        # (antes se capturaban guiones de rangos como "40.000 - 50.000")
        bullet_pattern = re.compile(r'^[ \t]*(?:[•\-\*▪▫·]|\d{1,2}[.)])[ \t]+([^\n]+)$', re.MULTILINE)
        text_lower = text.lower()

        for m in bullet_pattern.finditer(text):
            item = m.group(1).strip().rstrip('.;')
            if not (10 < len(item) < 100):
                continue
            section = self._section_at(text_lower, m.start())
            in_offer_section = self._NEUTRAL_MARKERS.search(
                text_lower, 0, m.start()) and section is None
            if in_offer_section:
                # Viñetas de "Qué ofrecemos" o "Funciones" no son requisitos
                continue
            if section == 'nice' or any(word in item.lower() for word in ['valorable', 'deseable', 'plus']):
                bullet_requirements['nice'].append(item)
            else:
                bullet_requirements['must'].append(item)

        return bullet_requirements
    
    def _extract_requirement_phrases(self, text: str) -> Dict[str, List[str]]:
        """Extrae frases que describen requisitos"""
        requirement_phrases = {'must': [], 'nice': []}
        
        # Patrones para frases de requisitos
        requirement_patterns = [
            r'experiencia (?:en|con) ([^.,\n]+)',
            r'conocimientos? (?:en|de) ([^.,\n]+)',
            r'dominio de ([^.,\n]+)',
            r'manejo de ([^.,\n]+)',
            r'capacidad (?:para|de) ([^.,\n]+)'
        ]
        
        text_lower = text.lower()
        for pattern in requirement_patterns:
            for m in re.finditer(pattern, text_lower):
                phrase = m.group(1).strip()
                if not (2 < len(phrase) < 50):
                    continue
                if self._section_at(text_lower, m.start()) == 'nice':
                    requirement_phrases['nice'].append(phrase)
                else:
                    requirement_phrases['must'].append(phrase)

        # Max 10 requisitos únicos por tipo, en orden de aparición
        for kind in ('must', 'nice'):
            requirement_phrases[kind] = list(dict.fromkeys(requirement_phrases[kind]))[:10]

        return requirement_phrases