# API Explorer JW

API assíncrona em FastAPI e navegador visual para explorar os conteúdos midiáticos (vídeos, áudios e legendas) do jw.org através da API pública do JW Mediator.

## 🚀 Funcionalidades

- **API Assíncrona (FastAPI + HTTPX):** Consulta o JW Mediator de forma não bloqueante com *connection pooling*, resolução paralela de imagens de fallback e mesclagem automática das categorias de destaque (`MergedFeatured`).
- **Descoberta Dinâmica de Idiomas:** Endpoint `/api/idiomas` que consulta em tempo real a lista oficial de idiomas suportados pelo JW Mediator.
- **Cache em Memória & CDN:** Cache LRU com TTL de 5 minutos (`TTLCache`) e cabeçalhos `Cache-Control` prontos para cache de borda na Vercel.
- **Contrato Tipado & Validação:** Schemas Pydantic para todas as respostas no Swagger (`/docs`) e ReDoc (`/redoc`), além de validação de parâmetros contra *path traversal*.
- **Navegador Visual (`/navegador`):** Interface web separada em `static/navegador.html` com seletor de idioma, filtro local, histórico de navegação e links diretos para download e legendas (`.vtt`).
- **Crawler/Scanner Profundo:** Script `mapear_arvore.py` para mapear toda a hierarquia de categorias e chaves da API.

## 🛠️ Tecnologias Utilizadas

- Python 3.11+
- FastAPI & Pydantic
- HTTPX (cliente HTTP assíncrono)
- Uvicorn
- Requests (usado no script CLI `mapear_arvore.py`)

## 📁 Estrutura do Projeto

```text
api-jw-medias/
├── api_midias.py          # Aplicação FastAPI, schemas, cache e rotas
├── static/
│   └── navegador.html     # Interface web do navegador de mídias
├── tests/
│   └── test_api.py        # Testes unitários e de integração (unittest)
├── mapear_arvore.py       # Crawler CLI da árvore de categorias
├── requirements.txt       # Dependências do projeto
└── vercel.json            # Configuração de deploy na Vercel
```

## 📦 Instalação e Execução Local

1. **Clone o repositório:**
   ```bash
   git clone <url-do-repositorio>
   cd api-jw-medias
   ```

2. **Instale as dependências:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Execute o servidor da API:**
   ```bash
   python api_midias.py
   ```
   > O servidor iniciará na porta `8001`. Você pode ajustar o nível de logs com a variável de ambiente `LOG_LEVEL` (padrão: `INFO`).

4. **Acesse:**
   - Swagger UI: [http://localhost:8001/docs](http://localhost:8001/docs)
   - ReDoc: [http://localhost:8001/redoc](http://localhost:8001/redoc)
   - Navegador Visual: [http://localhost:8001/navegador](http://localhost:8001/navegador)
   - Health Check: [http://localhost:8001/health](http://localhost:8001/health)

## 📡 Endpoints da API

| Método | Rota | Descrição |
| :--- | :--- | :--- |
| `GET` | `/` | Redireciona para `/navegador` |
| `GET` | `/health` | Retorna status e versão da API |
| `GET` | `/api/explorar` | Lista pastas e mídias de uma categoria ou da raiz |
| `GET` | `/api/idiomas` | Lista dinamicamente os idiomas oficiais do JW Mediator |
| `GET` | `/navegador` | Interface visual HTML/JS |

### `GET /api/explorar`

Parâmetros de query:
- `pasta` *(opcional)*: Chave da categoria (ex.: `Audio`, `VODMovies`, `MergedFeatured`). Omita para listar a raiz.
- `idioma` *(opcional, padrão `T`)*: Código do idioma no JW Mediator (ex.: `T` para Português, `E` para Inglês).

Exemplo de requisição:
```bash
curl "http://localhost:8001/api/explorar?pasta=VODMovies&idioma=T"
```

Exemplo de resposta:
```json
{
  "diretorio_atual": "Filmes",
  "chave_atual": "VODMovies",
  "idioma": "T",
  "total_itens": 2,
  "conteudo": [
    {
      "tipo": "pasta",
      "nome": "Longas-metragens",
      "chave": "VODMoviesFeature",
      "tem_subpastas": false,
      "imagem": "https://..."
    },
    {
      "tipo": "arquivo",
      "titulo": "Exemplo de Vídeo",
      "descricao": "Descrição da mídia",
      "imagem": "https://...",
      "data_publicacao": "14/12/2026",
      "duracao": "1:05:30",
      "total_formatos": 2,
      "downloads": [
        {
          "formato": "mp4",
          "resolucao": 720,
          "label": "720p",
          "tamanho_mb": 145.2,
          "duracao_segundos": 3930.0,
          "url_download": "https://..."
        }
      ],
      "legendas": [
        {
          "idioma": "T",
          "formato": "vtt",
          "url": "https://..."
        }
      ]
    }
  ]
}
```

### `GET /api/idiomas`

Parâmetros de query:
- `idioma` *(opcional, padrão `T`)*: Idioma de referência usado para traduzir o campo `nome`.
- `lingua_sinais` *(opcional)*: `true` para retornar apenas línguas de sinais, `false` para apenas idiomas falados.

Exemplo de requisição:
```bash
curl "http://localhost:8001/api/idiomas?idioma=T&lingua_sinais=false"
```

## 🧪 Testes Automatizados

Execute a suíte de testes unitários e de integração (com mocks das respostas do JW Mediator):

```bash
python -m unittest discover -s tests -v
```

## 🔍 Mapeamento da Árvore de Diretórios (Crawler)

Para listar todas as categorias, subcategorias e chaves de API disponíveis no site:

```bash
python mapear_arvore.py
```

## ☁️ Deploy na Vercel

O projeto possui um arquivo `vercel.json` configurado para rodar o FastAPI como Serverless Function.

1. Tenha o [Vercel CLI](https://vercel.com/cli) instalado ou conecte seu repositório GitHub ao painel da Vercel.
2. Na raiz do projeto, execute:
   ```bash
   vercel
   ```

## 📄 Licença e Termos de Uso

Este é um projeto não-oficial para propósitos educacionais, de pesquisa e de organização pessoal das mídias públicas disponíveis pelo JW.org. Todos os direitos e mídias pertencem a Watch Tower Bible and Tract Society of Pennsylvania.

Este projeto está em conformidade com os [Termos de Uso do jw.org](https://www.jw.org/pt/termos-de-uso/), que estabelecem:

> "Isso não proíbe a distribuição gratuita, sem fins comerciais, de aplicativos projetados para baixar arquivos eletrônicos como EPUB, PDF, MP3 e arquivos MP4 das áreas públicas deste site."
