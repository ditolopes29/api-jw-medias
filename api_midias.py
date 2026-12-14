from __future__ import annotations

import asyncio
from collections import OrderedDict
from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path
import time
from typing import Annotated, Literal, Union
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, RedirectResponse
import httpx
from pydantic import BaseModel, Field
import uvicorn

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("api_jw_medias")

MEDIATOR_BASE_URL = "https://b.jw-cdn.org/apis/mediator/v1"
STATIC_DIR = Path(__file__).resolve().parent / "static"
NAVEGADOR_HTML_PATH = STATIC_DIR / "navegador.html"

CHAVES_DESTAQUE = (
    "FeaturedLibraryVideos",
    "FeaturedLibraryLanding",
    "FeaturedSetTopBoxes",
)
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
CACHE_TTL_SECONDS = 300
CACHE_MAX_SIZE = 256
MAX_CONCURRENT_REQUESTS = 8
SAFE_KEY_PATTERN = r"^[A-Za-z0-9_-]{1,120}$"
SAFE_LANG_PATTERN = r"^[A-Za-z0-9_-]{1,10}$"


# ==========================================
# Cache em Memória com TTL
# ==========================================
class TTLCache:
    """Cache LRU simples em memória com expiração por TTL."""

    def __init__(self, maxsize: int = CACHE_MAX_SIZE, ttl: float = CACHE_TTL_SECONDS) -> None:
        self.maxsize = maxsize
        self.ttl = ttl
        self._store: OrderedDict[str, tuple[float, dict]] = OrderedDict()

    def get(self, key: str) -> dict | None:
        item = self._store.get(key)
        if item is None:
            return None
        expires_at, value = item
        if time.monotonic() >= expires_at:
            self._store.pop(key, None)
            return None
        self._store.move_to_end(key)
        return value

    def set(self, key: str, value: dict) -> None:
        expires_at = time.monotonic() + self.ttl
        self._store[key] = (expires_at, value)
        self._store.move_to_end(key)
        while len(self._store) > self.maxsize:
            self._store.popitem(last=False)

    def clear(self) -> None:
        self._store.clear()


api_cache = TTLCache()


# ==========================================
# Schemas Pydantic (Contrato da API)
# ==========================================
class DownloadOption(BaseModel):
    formato: str
    resolucao: int | None = None
    label: str = ""
    tamanho_mb: float
    duracao_segundos: float = 0
    url_download: str


class LegendaOption(BaseModel):
    idioma: str = ""
    formato: str = "vtt"
    url: str


class PastaItem(BaseModel):
    tipo: Literal["pasta"] = "pasta"
    nome: str
    chave: str
    tem_subpastas: bool = False
    imagem: str = ""


class ArquivoItem(BaseModel):
    tipo: Literal["arquivo"] = "arquivo"
    titulo: str
    descricao: str = ""
    imagem: str = ""
    data_publicacao: str = ""
    duracao: str = ""
    total_formatos: int
    downloads: list[DownloadOption]
    legendas: list[LegendaOption] = Field(default_factory=list)


ConteudoItem = Annotated[Union[PastaItem, ArquivoItem], Field(discriminator="tipo")]


class ExplorarResponse(BaseModel):
    diretorio_atual: str
    chave_atual: str
    idioma: str
    total_itens: int
    conteudo: list[ConteudoItem]


class IdiomaItem(BaseModel):
    codigo: str
    nome: str
    nome_nativo: str = ""
    locale: str = ""
    lingua_sinais: bool = False
    rtl: bool = False


class IdiomasResponse(BaseModel):
    idioma_referencia: str
    total_idiomas: int
    idiomas: list[IdiomaItem]


class HealthResponse(BaseModel):
    status: str
    version: str


# ==========================================
# Lifespan & Cliente HTTP Compartilhado
# ==========================================
def _create_async_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers={"User-Agent": DEFAULT_USER_AGENT},
        timeout=httpx.Timeout(10.0, connect=5.0),
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        follow_redirects=True,
    )


@asynccontextmanager
async def lifespan(application: FastAPI):
    application.state.http_client = _create_async_client()
    try:
        yield
    finally:
        await application.state.http_client.aclose()


app = FastAPI(
    title="API Explorer JW",
    description=(
        "API de mídias do JW Mediator com navegação assíncrona de pastas, "
        "cache em memória, fallback paralelo de imagens, duração e datas."
    ),
    version="4.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["*"],
)


async def _get_http_client() -> httpx.AsyncClient:
    client = getattr(app.state, "http_client", None)
    if client is None or client.is_closed:
        client = _create_async_client()
        app.state.http_client = client
    return client


# ==========================================
# Funções Auxiliares (Extratores e Formatadores)
# ==========================================
def extrair_melhor_imagem(imagens: dict, tamanho_preferido: str = "lg") -> str:
    if not isinstance(imagens, dict) or not imagens:
        return ""
    formatos_prioritarios = ("sqr", "lsr", "pnt", "wss")
    for formato in formatos_prioritarios:
        if isinstance(imagens.get(formato), dict) and tamanho_preferido in imagens[formato]:
            return str(imagens[formato][tamanho_preferido])
    for formato in formatos_prioritarios:
        tamanhos = imagens.get(formato)
        if isinstance(tamanhos, dict):
            for t in ("xl", "lg", "md", "sm", "xs"):
                if t in tamanhos:
                    return str(tamanhos[t])
    for tamanhos in imagens.values():
        if isinstance(tamanhos, dict) and tamanhos:
            return str(next(iter(tamanhos.values())))
    return ""


def extrair_todos_arquivos(arquivos: list) -> list[DownloadOption]:
    arquivos_extraidos: list[DownloadOption] = []
    urls_vistas: set[str] = set()
    for arq in arquivos or []:
        url = str(arq.get("progressiveDownloadURL", "")).strip()
        if not url or url in urls_vistas:
            continue
        urls_vistas.add(url)
        caminho_sem_query = url.split("?", 1)[0]
        formato = caminho_sem_query.rsplit(".", 1)[-1].lower() if "." in caminho_sem_query else "desconhecido"
        tamanho_mb = round((arq.get("filesize") or 0) / (1024 * 1024), 2)
        resolucao = arq.get("frameHeight")
        arquivos_extraidos.append(
            DownloadOption(
                formato=formato,
                resolucao=resolucao,
                label=str(arq.get("label") or ""),
                tamanho_mb=tamanho_mb,
                duracao_segundos=float(arq.get("duration") or 0),
                url_download=url,
            )
        )
    arquivos_extraidos.sort(key=lambda x: (x.resolucao or 0), reverse=True)
    return arquivos_extraidos


def extrair_legendas(item: dict) -> list[LegendaOption]:
    legendas: list[LegendaOption] = []
    urls_vistas: set[str] = set()
    for arq in item.get("files") or []:
        sub = arq.get("subtitles")
        if isinstance(sub, dict) and sub.get("url"):
            url = str(sub["url"])
            if url not in urls_vistas:
                urls_vistas.add(url)
                legendas.append(
                    LegendaOption(
                        idioma=str(sub.get("language") or item.get("language") or ""),
                        formato="vtt",
                        url=url,
                    )
                )
    return legendas


def formatar_data(data_iso: str) -> str:
    """Converte datas no formato YYYY-MM-DD para DD/MM/YYYY."""
    if not data_iso:
        return ""
    try:
        apenas_data = str(data_iso).split("T", 1)[0]
        ano, mes, dia = apenas_data.split("-")
        return f"{dia}/{mes}/{ano}"
    except ValueError:
        return str(data_iso)


def formatar_duracao(segundos: float | int | str) -> str:
    """Converte segundos totais em MM:SS ou HH:MM:SS."""
    try:
        seg = max(0, int(float(segundos)))
        minutos = seg // 60
        segundos_rest = seg % 60
        if minutos >= 60:
            horas = minutos // 60
            minutos_rest = minutos % 60
            return f"{horas}:{minutos_rest:02d}:{segundos_rest:02d}"
        return f"{minutos}:{segundos_rest:02d}"
    except (TypeError, ValueError):
        return ""


def formatar_item_midia(item: dict) -> ArquivoItem | None:
    """Converte um objeto de mídia bruto do Mediator em ArquivoItem."""
    lista_arquivos = extrair_todos_arquivos(item.get("files", []))
    if not lista_arquivos:
        return None
    data_bruta = item.get("firstPublished") or item.get("datetime") or ""
    duracao_api = item.get("durationFormattedHHMM")
    duracao_seg = lista_arquivos[0].duracao_segundos
    return ArquivoItem(
        titulo=str(item.get("title") or "Sem título"),
        descricao=str(item.get("description") or "").strip(),
        imagem=extrair_melhor_imagem(item.get("images", {}), tamanho_preferido="lg"),
        data_publicacao=formatar_data(data_bruta),
        duracao=str(duracao_api) if duracao_api else formatar_duracao(duracao_seg),
        total_formatos=len(lista_arquivos),
        downloads=lista_arquivos,
        legendas=extrair_legendas(item),
    )


async def fazer_requisicao(url: str, *, use_cache: bool = True) -> dict:
    if use_cache:
        cached = api_cache.get(url)
        if cached is not None:
            return cached

    client = await _get_http_client()
    try:
        resposta = await client.get(url)
    except httpx.TimeoutException as exc:
        logger.warning("Timeout ao acessar %s: %s", url, exc)
        raise HTTPException(
            status_code=504,
            detail="Tempo limite excedido ao consultar o servidor remoto.",
        ) from exc
    except httpx.RequestError as exc:
        logger.error("Erro de rede ao acessar %s: %s", url, exc)
        raise HTTPException(
            status_code=502,
            detail="Erro de comunicação com o servidor remoto.",
        ) from exc

    if resposta.status_code != 200:
        raise HTTPException(
            status_code=resposta.status_code,
            detail="Não foi possível acessar os dados no servidor remoto.",
        )

    try:
        dados = resposta.json()
    except ValueError as exc:
        logger.error("Resposta JSON inválida de %s", url)
        raise HTTPException(
            status_code=502,
            detail="O servidor remoto retornou uma resposta inválida.",
        ) from exc

    if use_cache:
        api_cache.set(url, dados)
    return dados


async def obter_imagem_fallback(
    chave: str,
    idioma: str,
    semaphore: asyncio.Semaphore,
) -> str:
    if not chave:
        return ""
    url = f"{MEDIATOR_BASE_URL}/categories/{quote(idioma, safe='')}/{quote(chave, safe='')}?detailed=1"
    async with semaphore:
        try:
            dados_resp = await fazer_requisicao(url)
        except HTTPException as exc:
            logger.debug("Fallback de imagem falhou para %s (%s): %s", chave, idioma, exc.detail)
            return ""

    dados = dados_resp.get("category", {})
    img = extrair_melhor_imagem(dados.get("images", {}), "xl")
    if img:
        return img

    midias = dados.get("media", [])
    if midias:
        img = extrair_melhor_imagem(midias[0].get("images", {}), "xl")
        if img:
            return img

    subs = dados.get("subcategories", [])
    if subs:
        img = extrair_melhor_imagem(subs[0].get("images", {}), "xl")
        if img:
            return img
    return ""


async def _montar_pastas_com_fallback(
    categorias_raw: list[dict],
    idioma: str,
) -> list[PastaItem]:
    """Monta a lista de pastas resolvendo imagens de fallback em paralelo."""
    semaphore = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)
    itens_iniciais: list[tuple[PastaItem, str | None]] = []

    for cat in categorias_raw:
        chave = str(cat.get("key") or "")
        imagem_direta = extrair_melhor_imagem(cat.get("images", {}), tamanho_preferido="xl")
        pasta_item = PastaItem(
            nome=str(cat.get("name") or "Sem Nome"),
            chave=chave,
            tem_subpastas=bool(cat.get("hasSubcategories", False)),
            imagem=imagem_direta,
        )
        itens_iniciais.append((pasta_item, None if imagem_direta else chave))

    indices_sem_imagem = [idx for idx, (_, chave_fb) in enumerate(itens_iniciais) if chave_fb]
    if indices_sem_imagem:
        resultados = await asyncio.gather(
            *(
                obter_imagem_fallback(itens_iniciais[idx][1] or "", idioma, semaphore)
                for idx in indices_sem_imagem
            ),
            return_exceptions=True,
        )
        for idx, resultado in zip(indices_sem_imagem, resultados):
            if isinstance(resultado, str) and resultado:
                itens_iniciais[idx][0].imagem = resultado

    return [item for item, _ in itens_iniciais]


# ==========================================
# Rotas da API (Back-end)
# ==========================================
@app.get("/", include_in_schema=False)
def raiz():
    return RedirectResponse(url="/navegador")


@app.get("/health", response_model=HealthResponse, summary="Verificação de saúde da API")
def health_check():
    return HealthResponse(status="ok", version=app.version)


@app.get(
    "/api/idiomas",
    response_model=IdiomasResponse,
    summary="Lista dinâmica de idiomas oficiais do JW Mediator",
)
async def listar_idiomas(
    response: Response,
    idioma: str = Query(
        "T",
        pattern=SAFE_LANG_PATTERN,
        description="Idioma de referência para os nomes exibidos (Ex: T para português, E para inglês)",
    ),
    lingua_sinais: bool | None = Query(
        None,
        description="Filtra opcionalmente por línguas de sinais (true) ou idiomas falados (false)",
    ),
):
    response.headers["Cache-Control"] = "public, max-age=3600, s-maxage=7200"
    idioma_seguro = quote(idioma, safe="")
    url = f"{MEDIATOR_BASE_URL}/languages/{idioma_seguro}/web"
    dados = await fazer_requisicao(url)

    idiomas_formatados: list[IdiomaItem] = []
    for item in dados.get("languages", []):
        codigo = str(item.get("code") or "").strip()
        if not codigo:
            continue
        eh_sinais = bool(item.get("isSignLanguage", False))
        if lingua_sinais is not None and eh_sinais != lingua_sinais:
            continue
        idiomas_formatados.append(
            IdiomaItem(
                codigo=codigo,
                nome=str(item.get("name") or codigo),
                nome_nativo=str(item.get("vernacular") or ""),
                locale=str(item.get("locale") or ""),
                lingua_sinais=eh_sinais,
                rtl=bool(item.get("isRTL", False)),
            )
        )

    return IdiomasResponse(
        idioma_referencia=idioma,
        total_idiomas=len(idiomas_formatados),
        idiomas=idiomas_formatados,
    )


@app.get(
    "/api/explorar",
    response_model=ExplorarResponse,
    summary="Navegador unificado de Pastas e Arquivos",
)
async def explorar_diretorio(
    response: Response,
    pasta: str | None = Query(
        None,
        pattern=SAFE_KEY_PATTERN,
        description="Deixe vazio para a Raiz ou passe a chave (Ex: Audio, VODMovies)",
    ),
    idioma: str = Query(
        "T",
        pattern=SAFE_LANG_PATTERN,
        description="Código do idioma no JW (Ex: T para português, E para inglês)",
    ),
):
    response.headers["Cache-Control"] = "public, max-age=300, s-maxage=600"
    conteudo: list[ConteudoItem] = []
    nome_atual = ""
    idioma_seguro = quote(idioma, safe="")

    # 1. TRATAMENTO DA RAIZ (Criando a Pasta Virtual)
    if not pasta:
        url = f"{MEDIATOR_BASE_URL}/categories/{idioma_seguro}?detailed=1"
        dados = await fazer_requisicao(url)
        categorias = dados.get("categories", [])
        nome_atual = "Raiz do Servidor"

        destaque_adicionado = False
        categorias_filtradas: list[dict] = []

        for cat in categorias:
            chave = cat.get("key")
            if chave in CHAVES_DESTAQUE:
                if not destaque_adicionado:
                    categorias_filtradas.append(
                        {
                            "key": chave,
                            "name": "⭐ Em Destaque",
                            "hasSubcategories": False,
                            "images": cat.get("images", {}),
                            "_virtual_key": "MergedFeatured",
                        }
                    )
                    destaque_adicionado = True
            else:
                categorias_filtradas.append(cat)

        pastas = await _montar_pastas_com_fallback(categorias_filtradas, idioma)
        for p, raw in zip(pastas, categorias_filtradas):
            if "_virtual_key" in raw:
                p.chave = raw["_virtual_key"]
        conteudo.extend(pastas)

    # 2. TRATAMENTO DA PASTA VIRTUAL (Buscando destaques em paralelo sem repetir)
    elif pasta == "MergedFeatured":
        nome_atual = "⭐ Em Destaque"
        urls = [
            f"{MEDIATOR_BASE_URL}/categories/{idioma_seguro}/{chave}?detailed=1"
            for chave in CHAVES_DESTAQUE
        ]
        respostas = await asyncio.gather(
            *(fazer_requisicao(url) for url in urls),
            return_exceptions=True,
        )

        ids_vistos: set[str] = set()
        for res in respostas:
            if isinstance(res, Exception):
                logger.warning("Erro ao carregar categoria em destaque: %s", res)
                continue
            for item in res.get("category", {}).get("media", []):
                identificador = str(item.get("guid") or item.get("title") or "")
                if identificador and identificador in ids_vistos:
                    continue
                if identificador:
                    ids_vistos.add(identificador)
                formatado = formatar_item_midia(item)
                if formatado is not None:
                    conteudo.append(formatado)

    # 3. TRATAMENTO NORMAL (Para todas as outras pastas)
    else:
        pasta_segura = quote(pasta, safe="")
        url = f"{MEDIATOR_BASE_URL}/categories/{idioma_seguro}/{pasta_segura}?detailed=1"
        dados = await fazer_requisicao(url)

        categoria = dados.get("category", {})
        categorias = categoria.get("subcategories", [])
        itens_midia = categoria.get("media", [])
        nome_atual = str(categoria.get("name") or pasta)

        pastas = await _montar_pastas_com_fallback(categorias, idioma)
        conteudo.extend(pastas)

        for item in itens_midia:
            formatado = formatar_item_midia(item)
            if formatado is not None:
                conteudo.append(formatado)

    return ExplorarResponse(
        diretorio_atual=nome_atual,
        chave_atual=pasta or "",
        idioma=idioma,
        total_itens=len(conteudo),
        conteudo=conteudo,
    )


# ==========================================
# Rota Visual (Front-end Integrado)
# ==========================================
@app.get("/navegador", response_class=HTMLResponse, summary="Interface Visual do Navegador")
def interface_visual():
    if not NAVEGADOR_HTML_PATH.is_file():
        raise HTTPException(status_code=500, detail="Arquivo da interface não encontrado.")
    return HTMLResponse(content=NAVEGADOR_HTML_PATH.read_text(encoding="utf-8"))


# ==========================================
# Execução do Servidor
# ==========================================
if __name__ == "__main__":
    print("Iniciando a API Explorer na porta 8001...")
    uvicorn.run("api_midias:app", host="0.0.0.0", port=8001, reload=True)
