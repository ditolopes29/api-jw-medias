import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import api_midias


class TestFormatadoresEExtratores(unittest.TestCase):
    def test_extrair_melhor_imagem_prioridade_e_fallback(self):
        imagens = {
            "wss": {"lg": "https://cdn.example/wss-lg.jpg"},
            "sqr": {"md": "https://cdn.example/sqr-md.jpg", "lg": "https://cdn.example/sqr-lg.jpg"},
        }
        self.assertEqual(
            api_midias.extrair_melhor_imagem(imagens, "lg"),
            "https://cdn.example/sqr-lg.jpg",
        )
        self.assertEqual(
            api_midias.extrair_melhor_imagem({"wss": {"sm": "https://cdn.example/wss-sm.jpg"}}, "xl"),
            "https://cdn.example/wss-sm.jpg",
        )
        self.assertEqual(api_midias.extrair_melhor_imagem({}, "lg"), "")

    def test_extrair_todos_arquivos_dedup_e_ordenacao(self):
        arquivos = [
            {
                "progressiveDownloadURL": "https://cdn.example/video_360.mp4?token=1",
                "filesize": 10 * 1024 * 1024,
                "frameHeight": 360,
                "duration": 90,
                "label": "360p",
            },
            {
                "progressiveDownloadURL": "https://cdn.example/video_360.mp4?token=1",
                "filesize": 10 * 1024 * 1024,
                "frameHeight": 360,
                "duration": 90,
            },
            {
                "progressiveDownloadURL": "https://cdn.example/video_720.mp4",
                "filesize": 25 * 1024 * 1024,
                "frameHeight": 720,
                "duration": 90,
                "label": "720p",
            },
        ]
        resultado = api_midias.extrair_todos_arquivos(arquivos)
        self.assertEqual(len(resultado), 2)
        self.assertEqual(resultado[0].resolucao, 720)
        self.assertEqual(resultado[0].formato, "mp4")
        self.assertEqual(resultado[0].tamanho_mb, 25.0)
        self.assertEqual(resultado[1].resolucao, 360)

    def test_formatar_data(self):
        self.assertEqual(api_midias.formatar_data("2026-12-14T10:00:00Z"), "14/12/2026")
        self.assertEqual(api_midias.formatar_data(""), "")
        self.assertEqual(api_midias.formatar_data("formato-livre"), "formato-livre")

    def test_formatar_duracao(self):
        self.assertEqual(api_midias.formatar_duracao(65), "1:05")
        self.assertEqual(api_midias.formatar_duracao(3661), "1:01:01")
        self.assertEqual(api_midias.formatar_duracao("invalido"), "")

    def test_ttl_cache_expiracao_e_limite(self):
        cache = api_midias.TTLCache(maxsize=2, ttl=60)
        cache.set("a", {"v": 1})
        cache.set("b", {"v": 2})
        cache.set("c", {"v": 3})
        self.assertIsNone(cache.get("a"))
        self.assertEqual(cache.get("b"), {"v": 2})
        self.assertEqual(cache.get("c"), {"v": 3})


class TestEndpointsAPI(unittest.TestCase):
    def setUp(self):
        api_midias.api_cache.clear()
        self.client = TestClient(api_midias.app)

    def test_health_e_navegador_e_raiz(self):
        resp_health = self.client.get("/health")
        self.assertEqual(resp_health.status_code, 200)
        self.assertEqual(resp_health.json()["status"], "ok")

        resp_nav = self.client.get("/navegador")
        self.assertEqual(resp_nav.status_code, 200)
        self.assertIn("Navegador JW API", resp_nav.text)

        resp_root = self.client.get("/", follow_redirects=False)
        self.assertEqual(resp_root.status_code, 307)
        self.assertEqual(resp_root.headers["location"], "/navegador")

    def test_validacao_parametros_previne_path_traversal(self):
        resp = self.client.get("/api/explorar", params={"pasta": "../etc/passwd"})
        self.assertEqual(resp.status_code, 422)

        resp_lang = self.client.get("/api/explorar", params={"idioma": "T?x=1"})
        self.assertEqual(resp_lang.status_code, 422)

    @patch("api_midias.fazer_requisicao", new_callable=AsyncMock)
    def test_explorar_raiz_com_destaque_e_fallback_paralelo(self, mock_req):
        async def fake_fetch(url: str, **kwargs):
            if url.endswith("/categories/T?detailed=1"):
                return {
                    "categories": [
                        {"key": "FeaturedLibraryVideos", "name": "Destaque 1", "images": {}},
                        {"key": "FeaturedSetTopBoxes", "name": "Destaque 2", "images": {}},
                        {
                            "key": "VODMovies",
                            "name": "Filmes",
                            "hasSubcategories": True,
                            "images": {"sqr": {"xl": "https://cdn.example/filmes.jpg"}},
                        },
                    ]
                }
            if "/FeaturedLibraryVideos" in url:
                return {
                    "category": {
                        "images": {"sqr": {"xl": "https://cdn.example/destaque-fb.jpg"}}
                    }
                }
            return {"category": {}}

        mock_req.side_effect = fake_fetch
        resp = self.client.get("/api/explorar")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["diretorio_atual"], "Raiz do Servidor")
        self.assertEqual(data["total_itens"], 2)
        self.assertEqual(data["conteudo"][0]["chave"], "MergedFeatured")
        self.assertEqual(data["conteudo"][0]["imagem"], "https://cdn.example/destaque-fb.jpg")
        self.assertEqual(data["conteudo"][1]["chave"], "VODMovies")
        self.assertIn("max-age=300", resp.headers.get("cache-control", ""))

    @patch("api_midias.fazer_requisicao", new_callable=AsyncMock)
    def test_explorar_merged_featured_deduplicacao(self, mock_req):
        async def fake_fetch(url: str, **kwargs):
            return {
                "category": {
                    "media": [
                        {
                            "guid": "media-1",
                            "title": "Vídeo Único",
                            "firstPublished": "2026-01-15T12:00:00Z",
                            "files": [
                                {
                                    "progressiveDownloadURL": "https://cdn.example/v1.mp4",
                                    "filesize": 2097152,
                                    "frameHeight": 720,
                                    "duration": 125,
                                    "subtitles": {"url": "https://cdn.example/v1.vtt", "language": "T"},
                                }
                            ],
                        }
                    ]
                }
            }

        mock_req.side_effect = fake_fetch
        resp = self.client.get("/api/explorar", params={"pasta": "MergedFeatured"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["total_itens"], 1)
        item = data["conteudo"][0]
        self.assertEqual(item["titulo"], "Vídeo Único")
        self.assertEqual(item["data_publicacao"], "15/01/2026")
        self.assertEqual(item["duracao"], "2:05")
        self.assertEqual(len(item["legendas"]), 1)

    @patch("api_midias.fazer_requisicao", new_callable=AsyncMock)
    def test_listar_idiomas_dinamico_e_filtro(self, mock_req):
        mock_req.return_value = {
            "languages": [
                {
                    "code": "T",
                    "locale": "pt",
                    "vernacular": "Português (Brasil)",
                    "name": "Português (Brasil)",
                    "isSignLanguage": False,
                    "isRTL": False,
                },
                {
                    "code": "LSB",
                    "locale": "bzs",
                    "vernacular": "Língua de sinais brasileira",
                    "name": "Língua Brasileira de Sinais",
                    "isSignLanguage": True,
                    "isRTL": False,
                },
            ]
        }

        resp = self.client.get("/api/idiomas", params={"idioma": "T"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["idioma_referencia"], "T")
        self.assertEqual(data["total_idiomas"], 2)
        self.assertEqual(data["idiomas"][0]["codigo"], "T")

        resp_sinais = self.client.get(
            "/api/idiomas", params={"idioma": "T", "lingua_sinais": "true"}
        )
        self.assertEqual(resp_sinais.status_code, 200)
        data_sinais = resp_sinais.json()
        self.assertEqual(data_sinais["total_idiomas"], 1)
        self.assertEqual(data_sinais["idiomas"][0]["codigo"], "LSB")
        self.assertTrue(data_sinais["idiomas"][0]["lingua_sinais"])


if __name__ == "__main__":
    unittest.main()
