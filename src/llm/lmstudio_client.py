from openai import OpenAI, APIConnectionError, APITimeoutError, NotFoundError
import json
import logging
import threading
import time
from typing import Dict, Optional
from config.settings import settings


class LMStudioClient:
    """Cliente para interactuar con LM Studio local.

    La disponibilidad no se fija al arrancar: si LM Studio no responde, se vuelve a
    comprobar (como mucho cada `settings.lmstudio_recheck_seconds`) la próxima vez que
    alguien pregunte por `available`. Así JobFit detecta LM Studio aunque se abra
    después, y deja de usarlo si se cierra, sin reiniciar la app ni el contenedor.
    """

    # Comprobación rápida: si LM Studio no está, no queremos bloquear la interfaz
    CHECK_TIMEOUT_SECONDS = 5.0

    def __init__(self):
        self.logger = logging.getLogger(__name__)
        self.base_url = settings.lmstudio_base_url
        self.model = settings.lmstudio_model
        # Crear el cliente no abre ninguna conexión
        self.client = OpenAI(
            base_url=self.base_url,
            api_key=settings.lmstudio_api_key,  # LM Studio no la necesita; Groq u otros sí
            timeout=90.0  # Timeout de 90 segundos para procesamiento de IA
        )
        self._available = False
        self._last_check = 0.0
        self._lock = threading.Lock()
        # Por hilo: la interfaz atiende a varios usuarios con este mismo cliente
        self._last_response = threading.local()

        if settings.use_lmstudio:
            self._check_availability(verbose=True)
        else:
            self.logger.info("LM Studio desactivado (USE_LMSTUDIO=false): modo básico por reglas")

    @property
    def available(self) -> bool:
        """True si LM Studio responde. Si no respondía, se reintenta tras el intervalo."""
        if not settings.use_lmstudio:
            return False
        if not self._available and time.monotonic() - self._last_check >= settings.lmstudio_recheck_seconds:
            self._check_availability(verbose=False)
        return self._available

    @available.setter
    def available(self, value: bool) -> None:
        self._available = bool(value)
        self._last_check = time.monotonic()

    @property
    def last_response_cut(self) -> bool:
        """True si la última consulta de este hilo se descartó por llegar cortada"""
        return getattr(self._last_response, 'cut', False)

    def refresh(self) -> bool:
        """Comprueba ahora mismo la conexión, sin esperar al intervalo de reintento"""
        if not settings.use_lmstudio:
            return False
        return self._check_availability(verbose=False)

    def _mark_unavailable(self, reason: str) -> None:
        if self._available:
            self.logger.warning(f"⚠️ LM Studio ha dejado de responder ({reason}). "
                                f"Modo básico hasta que vuelva; se reintentará automáticamente.")
        self.available = False

    def _check_availability(self, verbose: bool = True) -> bool:
        """Verifica si LM Studio está disponible.

        verbose=True (al arrancar) muestra el diagnóstico completo. En los reintentos
        solo se registra el cambio de estado, para no llenar los logs.
        """
        with self._lock:
            was_available = self._available
            if verbose:
                self.logger.info("="*60)
                self.logger.info("🤖 VERIFICANDO CONEXIÓN CON LM STUDIO")
                self.logger.info(f"📍 URL: {self.base_url}")
                self.logger.info("="*60)

            try:
                quick_client = self.client.with_options(timeout=self.CHECK_TIMEOUT_SECONDS, max_retries=0)
                models_response = quick_client.models.list()
                available_models = [model.id for model in models_response.data]

                if not available_models:
                    if verbose or was_available:
                        self.logger.warning("⚠️ No hay modelos cargados en LM Studio")
                        self.logger.warning("💡 Abre LM Studio y carga un modelo en la pestaña 'Local Server'")
                    self.available = False
                    return False

                # Verificar si el modelo configurado está disponible
                if settings.lmstudio_model in available_models:
                    self.model = settings.lmstudio_model
                elif self.model not in available_models:
                    # Usar el primer modelo disponible
                    self.model = available_models[0]

                if verbose or not was_available:
                    self.logger.info("="*60)
                    self.logger.info("✅ LM STUDIO CONECTADO EXITOSAMENTE")
                    self.logger.info(f"   Modelos: {', '.join(available_models[:5])}")
                    self.logger.info(f"   Usando modelo: {self.model}")
                    self.logger.info("="*60)
                self.available = True
                return True

            except Exception as e:
                if verbose:
                    self.logger.error("="*60)
                    self.logger.error("❌ LM STUDIO NO DISPONIBLE")
                    self.logger.error(f"No se puede conectar a LM Studio en {self.base_url}")
                    self.logger.error(f"Error: {type(e).__name__}: {e}")
                    self.logger.error("💡 Verifica que LM Studio está abierto y el servidor local iniciado (puerto 1234)")
                    self.logger.error(f"💡 Funcionará en modo básico (reglas) y se reintentará cada "
                                      f"{settings.lmstudio_recheck_seconds}s")
                    self.logger.error("="*60)
                elif was_available:
                    self.logger.warning(f"⚠️ LM Studio ha dejado de responder: {type(e).__name__}")
                else:
                    self.logger.debug(f"LM Studio sigue sin responder: {type(e).__name__}")
                self.available = False
                return False

    def chat_completion(self, prompt: str, system_message: str = None, temperature: float = 0.1, max_tokens: int = 2000) -> Optional[str]:
        """Realiza una consulta a LM Studio.

        Devuelve None si falla o si la respuesta llega cortada (véase `last_response_cut`).
        """
        self._last_response.cut = False
        if not self.available:
            self.logger.warning("🚫 LM Studio no disponible, no se puede hacer la consulta")
            return None
        
        try:
            messages = []
            
            if system_message:
                messages.append({
                    'role': 'system',
                    'content': system_message
                })
            
            messages.append({
                'role': 'user',
                'content': prompt
            })
            
            self.logger.info("🤖 Enviando petición a LM Studio...")
            self.logger.debug(f"   Modelo: {self.model}")
            self.logger.debug(f"   Temperature: {temperature}")
            self.logger.debug(f"   Prompt length: {len(prompt)} caracteres")
            
            import time
            start_time = time.time()
            
            response = self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                top_p=0.9,
                timeout=120.0  # Timeout específico de 2 minutos para completions
            )
            
            elapsed_time = time.time() - start_time
            choice = response.choices[0]
            if getattr(choice, 'finish_reason', None) == 'length':
                # Un CV o un JSON a medias no se puede dar por bueno. El servicio sigue disponible.
                self._last_response.cut = True
                self.logger.warning(
                    f"⚠️ Respuesta descartada: se ha cortado por longitud "
                    f"(tokens de entrada: {getattr(response.usage, 'prompt_tokens', 'N/A')}, "
                    f"de salida: {getattr(response.usage, 'completion_tokens', 'N/A')}, "
                    f"máximo de salida: {max_tokens})")
                return None

            response_content = choice.message.content
            
            self.logger.info(f"✅ Respuesta recibida en {elapsed_time:.2f}s")
            self.logger.debug(f"   Respuesta length: {len(response_content)} caracteres")
            self.logger.debug(f"   Tokens usados: {getattr(response.usage, 'total_tokens', 'N/A')}")
            
            return response_content

        except Exception as e:
            # LM Studio cerrado o modelo descargado: pasar a modo básico y reintentar más tarde.
            # Un timeout no cuenta: el modelo puede estar simplemente tardando.
            if isinstance(e, NotFoundError) or (
                    isinstance(e, APIConnectionError) and not isinstance(e, APITimeoutError)):
                self._mark_unavailable(type(e).__name__)
            self.logger.error("="*60)
            self.logger.error("❌ ERROR EN CONSULTA A LM STUDIO")
            self.logger.error(f"Tipo: {type(e).__name__}")
            self.logger.error(f"Mensaje: {e}")
            self.logger.error("="*60)
            return None
    
    def extract_job_info(self, job_text: str) -> Optional[Dict]:
        """Extrae información de ofertas de trabajo usando LM Studio"""
        self.logger.info("📊 Extrayendo información de oferta con LM Studio...")
        
        system_message = """Eres un experto en análisis de ofertas de trabajo. Tu tarea es extraer información estructurada de ofertas de trabajo y devolver SOLO un JSON válido sin texto adicional.

El JSON debe tener esta estructura exacta:
{
    "title": "Título del puesto",
    "seniority": "Junior/Mid/Senior",
    "location": "Ubicación",
    "salary_range": "Rango salarial si se menciona",
    "must_have": ["lista", "de", "requisitos", "obligatorios"],
    "nice_to_have": ["lista", "de", "requisitos", "deseables"],
    "years_experience": "Años de experiencia requeridos",
    "education": "Educación requerida",
    "description": "Resumen de la descripción"
}

Instrucciones:
- Extrae TODOS los requisitos técnicos mencionados
- Distingue entre requisitos obligatorios (must_have) y deseables (nice_to_have)
- Si no se especifica algo, usa null
- Devuelve SOLO el JSON, sin explicaciones"""

        prompt = f"""Analiza esta oferta de trabajo y extrae la información estructurada:

{job_text}

Responde SOLO con el JSON estructurado:"""

        response = self.chat_completion(prompt, system_message, temperature=0.1)
        
        if response:
            try:
                # Limpiar la respuesta para extraer solo el JSON
                cleaned_response = response.strip()
                
                # Buscar el JSON en la respuesta
                json_start = cleaned_response.find('{')
                json_end = cleaned_response.rfind('}') + 1
                
                if json_start != -1 and json_end != -1:
                    json_str = cleaned_response[json_start:json_end]
                    result = json.loads(json_str)
                    self.logger.info("✅ JSON parseado correctamente")
                    self.logger.debug(f"   Título: {result.get('title', 'N/A')}")
                    self.logger.debug(f"   Must-have: {len(result.get('must_have', []))} items")
                    self.logger.debug(f"   Nice-to-have: {len(result.get('nice_to_have', []))} items")
                    return result
                else:
                    self.logger.error("❌ No se encontró JSON válido en la respuesta")
                    self.logger.debug(f"Respuesta: {response[:200]}...")
                
            except json.JSONDecodeError as e:
                self.logger.error("❌ Error parsing JSON de LM Studio")
                self.logger.error(f"   Error: {e}")
                self.logger.debug(f"   Respuesta: {response[:500]}...")
        else:
            self.logger.warning("⚠️ No se recibió respuesta de LM Studio")
        
        return None
    
    def get_available_models(self) -> list:
        """Obtiene la lista de modelos disponibles"""
        try:
            if not self.client:
                return []
            models_response = self.client.models.list()
            return [model.id for model in models_response.data]
        except Exception:
            return []
    
    def is_model_available(self, model_name: str) -> bool:
        """Verifica si un modelo específico está disponible"""
        available_models = self.get_available_models()
        return model_name in available_models


# Instancia global del cliente LM Studio
lmstudio_client = LMStudioClient()
