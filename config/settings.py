from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    # LM Studio configuration
    lmstudio_base_url: str = "http://localhost:1234/v1"
    lmstudio_model: str = "local-model"  # Se seleccionará el primer modelo disponible
    use_lmstudio: bool = True  # Priorizar LM Studio por defecto
    # Si LM Studio no responde, se vuelve a comprobar como mucho cada N segundos
    # (así se detecta si se abre después de arrancar JobFit, sin reiniciar)
    lmstudio_recheck_seconds: int = 30
    # LM Studio no necesita clave. Para otro servidor compatible con la API de OpenAI
    # (p. ej. Groq en la demo online) se indica aquí, por variable de entorno o secreto.
    lmstudio_api_key: str = "lm-studio"
    # Nombre del servicio de IA que se muestra en la interfaz
    llm_provider_name: str = "LM Studio"

    # Demo pública (Hugging Face Spaces): avisa de que los datos salen a una API externa
    # y desactiva el diagnóstico y los logs, que mostrarían la actividad de otros usuarios
    demo_mode: bool = False

    # Model configurations
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    llm_model: str = "gpt-4o-mini"
    
    # Scraping settings
    scraping_timeout: int = 30
    max_retries: int = 3
    user_agent: str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    
    # Processing limits
    max_cv_size_mb: int = 10
    max_job_description_length: int = 10000
    
    # Matching thresholds
    semantic_similarity_threshold: float = 0.7
    exact_match_threshold: float = 0.9
    
    # Export settings
    export_format: str = "docx"
    template_path: str = "data/templates/"
    temp_path: str = "data/temp/"
    
    class Config:
        env_file = ".env"

settings = Settings()