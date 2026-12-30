"""Testes unitários do motor de similaridade, tabela DOM, credenciais e replay de módulos."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from demo_data import obter_catalogo_destino_demo, obter_centrais_demo, obter_projetos_demo
from src.cloner import ProjetoCloner
from src.cortecloud_client import (
    _classificar_tipo_projeto,
    _eh_vinculo_pendente,
    parsear_linha_tabela_servicos,
)
from src.credentials import carregar_credenciais, remover_credenciais, salvar_credenciais
from src.material_matcher import encontrar_melhores_substitutos, is_match_exato
from src.models import Material, TipoMaterial, TipoProjeto
from src.module_replay import aplicar_mapeamento_no_payload, extrair_ids_materiais_recursivo
from src.storage import MapeamentoStorage, carregar_projeto_json, gerar_planilha_tsv_cortecloud


class TestCorteCloudCloner(unittest.TestCase):
    def test_parse_tabela_meus_servicos_real(self) -> None:
        linha_1 = [
            "24896674",
            "Alfredo - cozinha",
            "Serviço sem vínculo\nServiço com módulos",
            "Mestre Marceneiro Dom Pedro",
            "Aguardando autorização\n28/12/26 21:49",
        ]
        linha_2 = [
            "24857178",
            "Alfredo - Cozinha",
            "Serviço com módulos",
            "Rei do Compensado",
            "Projetando\n27/12/26 20:01",
        ]
        p1 = parsear_linha_tabela_servicos(linha_1)
        p2 = parsear_linha_tabela_servicos(linha_2)
        self.assertIsNotNone(p1)
        self.assertEqual(p1["id"], "24896674")
        self.assertEqual(p1["titulo"], "Alfredo - cozinha")
        self.assertEqual(p1["tipo"], TipoProjeto.MODULOS.value)
        self.assertEqual(p1["central_nome"], "Mestre Marceneiro Dom Pedro")
        self.assertEqual(p2["id"], "24857178")
        self.assertEqual(p2["central_nome"], "Rei do Compensado")

    def test_credenciais_criptografadas(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cred_file = Path(tmp) / "credentials.json"
            salvar_credenciais("alfredo@exemplo.com", "minhaSenha#123", cred_file=cred_file)
            texto_bruto = cred_file.read_text(encoding="utf-8")
            self.assertNotIn("minhaSenha#123", texto_bruto)
            recuperado = carregar_credenciais(cred_file=cred_file)
            self.assertEqual(recuperado, ("alfredo@exemplo.com", "minhaSenha#123"))
            remover_credenciais(cred_file=cred_file)
            self.assertIsNone(carregar_credenciais(cred_file=cred_file))

    def test_separacao_central_vs_projeto_e_vinculo_pendente(self) -> None:
        central_aceita = {"id": 93, "name": "GMAD Campinas", "city": "Campinas", "approved": True}
        central_pendente = {"id": 643, "name": "Madeiranit Leme", "city": "Leme", "status_vinculo": "pendente"}
        projeto_modulos = {"id": 5001, "title": "Cozinha Apt 402", "client_name": "Mariana", "has_modules": True}

        self.assertFalse(_eh_vinculo_pendente(central_aceita))
        self.assertTrue(_eh_vinculo_pendente(central_pendente))
        self.assertEqual(_classificar_tipo_projeto(projeto_modulos), TipoProjeto.MODULOS.value)

    def test_match_exato_e_sugestao_freijo(self) -> None:
        a = Material(id="1", codigo="DUR-BTX-18", nome="MDF Branco TX Duratex 18mm", tipo=TipoMaterial.CHAPA, espessura_mm=18)
        b = Material(id="2", codigo="DUR-BTX-18", nome="MDF Branco TX Duratex 18mm", tipo=TipoMaterial.CHAPA, espessura_mm=18)
        self.assertTrue(is_match_exato(a, b))

        projeto = obter_projetos_demo()[0]
        origem = projeto.materiais["ch_freijo_18"]
        exato, sugestoes = encontrar_melhores_substitutos(origem, obter_catalogo_destino_demo("central_destino_02"), limite=3)
        self.assertIsNone(exato)
        self.assertEqual(sugestoes[0].material.id, "dst_freijo_gua_18")

    def test_extracao_e_substituicao_recursiva_em_modulo(self) -> None:
        projeto = obter_projetos_demo()[0]
        balcao = projeto.modulos[0]
        ids = extrair_ids_materiais_recursivo(balcao.payload_bruto)
        self.assertIn("ch_freijo_18", ids)

        novo_freijo = Material(id="dst_freijo_gua_18", codigo="GUA-FRJ-18", nome="MDF Freijó Natural Guararapes 18mm")
        payload_atualizado, qtd, _ = aplicar_mapeamento_no_payload(
            balcao.payload_bruto, {"ch_freijo_18": novo_freijo}, central_destino_id="central_destino_02"
        )
        self.assertEqual(qtd, 2)
        self.assertEqual(payload_atualizado["doors"][0]["material_id"], "dst_freijo_gua_18")

    def test_clonagem_servico_com_modulos_e_replay_json(self) -> None:
        projeto = obter_projetos_demo()[0]
        central_destino = obter_centrais_demo()[1]
        catalogo = obter_catalogo_destino_demo(central_destino.id)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            storage = MapeamentoStorage(filepath=tmp_path / "mappings.json")
            cloner = ProjetoCloner(storage=storage, pasta_exports=tmp_path / "exports")

            novo, relatorio = cloner.clonar(projeto, central_destino, catalogo, lambda o, s, c, m: (s[0].material, True))
            self.assertEqual(relatorio.modalidade, TipoProjeto.MODULOS.value)
            self.assertEqual(relatorio.total_modulos, 2)
            self.assertTrue(Path(relatorio.arquivo_modulos_replay).exists())
            recarregado = carregar_projeto_json(Path(relatorio.arquivo_exportado))
            self.assertEqual(recarregado.central_origem.id, central_destino.id)

    def test_geracao_tsv_cortecloud(self) -> None:
        projeto = obter_projetos_demo()[0]
        self.assertEqual(len(gerar_planilha_tsv_cortecloud(projeto).strip().splitlines()), 4)




class TestCorteCloudRealApiParsers(unittest.TestCase):
    def test_parsear_centrais_api(self):
        from src.cortecloud_client import parsear_centrais_api

        payload = [
            {"id": 93, "name": "GMAD Campinas", "city": "Campinas", "uf": "SP", "pending": True, "active": False},
            {"id": 2, "name": "Rei do Compensado", "city": "Campinas", "uf": "SP", "pending": False, "active": True},
        ]
        centrais = parsear_centrais_api(payload, source_url="https://api.cortecloud.com.br/api-servicos-carpenter/users/companies")
        self.assertEqual(len(centrais), 2)
        self.assertTrue(centrais[0].vinculo_pendente)
        self.assertFalse(centrais[1].vinculo_pendente)
        self.assertEqual(centrais[1].cidade, "Campinas - SP")

    def test_parsear_servicos_api(self):
        from src.cortecloud_client import parsear_servicos_api

        payload = {
            "data": [
                {
                    "service": 24896674,
                    "company_id": 20,
                    "company": "Mestre Marceneiro Dom Pedro",
                    "client": "Alfredo - cozinha",
                    "status": 4,
                    "archived_by_carpenter": False,
                    "moduli_generation": True,
                    "is_strip": False,
                    "created_on_hellomob_web": True,
                },
                {
                    "service": 22107064,
                    "company_id": 93,
                    "company": "GMAD Campinas",
                    "client": "Alfredo - Área gourmet",
                    "status": 20,
                    "archived_by_carpenter": True,
                    "moduli_generation": True,
                    "is_strip": False,
                },
            ]
        }
        ativos = parsear_servicos_api(payload, incluir_arquivados=False)
        self.assertEqual(len(ativos), 1)
        self.assertEqual(ativos[0]["id"], "24896674")
        self.assertEqual(ativos[0]["tipo"], "servico_com_modulos")
        self.assertEqual(ativos[0]["central_nome"], "Mestre Marceneiro Dom Pedro")
        self.assertEqual(ativos[0]["status"], "Aguardando autorização")

        todos = parsear_servicos_api(payload, incluir_arquivados=True)
        self.assertEqual(len(todos), 2)

    def test_parsear_tabela_pecas_dom(self):
        from src.cortecloud_client import parsear_tabela_pecas_dom

        linhas = [
            {
                "cols": [
                    "1",
                    "Lateral direita",
                    "1",
                    "Alfredo - cozinha",
                    "Mdf 18 Mm Branco Texturizado 2f Eucatex ®",
                    "197.0",
                    "610.0",
                    "",
                    "Fita 0.4 X 22 Mm Verde Mar Matt Proadec ®",
                    "", "", "", "", "",
                ],
                "checks": [False, False, False, False, False, False, False, True, False, True, False, False, False, False],
            }
        ]
        pecas, materiais = parsear_tabela_pecas_dom(linhas)
        self.assertEqual(len(pecas), 1)
        self.assertEqual(pecas[0].funcao, "Lateral direita")
        self.assertEqual(pecas[0].comprimento_mm, 197.0)
        self.assertEqual(pecas[0].largura_mm, 610.0)
        self.assertEqual(len(materiais), 2)
        self.assertIsNotNone(pecas[0].fitas.c1_material_id)
        fita_mat = materiais[pecas[0].fitas.c1_material_id]
        self.assertEqual(fita_mat.espessura_mm, 0.4)

    def test_sanitizar_dados_debug(self):
        from src.cortecloud_client import sanitizar_dados_debug

        bruto = {
            "url": "https://api.cortecloud.com.br/test",
            "user": {"email": "teste@exemplo.com", "auth_token": "segredo123", "name": "Alfredo"},
            "password": "minha_senha_super_secreta",
        }
        limpo = sanitizar_dados_debug(bruto)
        self.assertEqual(limpo["user"]["email"], "***REDACTED***")
        self.assertEqual(limpo["user"]["auth_token"], "***REDACTED***")
        self.assertEqual(limpo["password"], "***REDACTED***")
        self.assertEqual(limpo["user"]["name"], "Alfredo")



class TestHelloMobParser(unittest.TestCase):
    def _sample_hellomob_data(self) -> dict:
        return {
            "snapshot": "snap-123",
            "client": "Alfredo",
            "companyId": 20,
            "companyName": "Interna",
            "furniture": ["cozinha"],
            "dimension": {"cozinha": {"altura": 2894, "largura": 3676, "profundidade": 5700}},
            "unit": "mm",
            "modules": [
                {
                    "uuid": "mod-1",
                    "id": "prateleira_avulsa",
                    "name": "Prateleira apoio",
                    "altura": 18,
                    "largura": 600,
                    "profundidade": 500,
                    "quantidade": 3,
                    "preferences": {
                        "d": {"fitagem_prateleiras": "lado1"},
                        "c": {
                            "corpo": {"id": 9541, "espessura": 18, "textura": "branco.jpg", "ocultar": False},
                            "travessas": {"id": 376, "espessura": 18, "textura": "branco.jpg", "ocultar": True},
                        },
                        "f": {
                            "corpo": {"id": 64221, "espessura": 0.4, "textura": "verde.png", "ocultar": False},
                            "tamponamento": {"id": 38838, "espessura": 0.4, "textura": "oculto.jpg", "ocultar": True},
                        },
                    },
                    "hash": {
                        "attributes": {
                            "categoria": "aereo",
                            "chapa_corpo": 9541,
                            "chapa_travessas": 376,
                            "fita_corpo": 64221,
                            "fita_tamponamento": 38838,
                        }
                    },
                    "lista": [
                        {
                            "c": 600,
                            "l": 500,
                            "quantity": 1,
                            "function": "Prateleira",
                            "complement": "Prateleira apoio",
                            "board_id": 9541,
                            "rotate": False,
                            "c1_edge_id": 64221,
                            "c2_edge_id": None,
                            "l1_edge_id": None,
                            "l2_edge_id": None,
                            "machining_compiled": {
                                "startSide": 0,
                                "verticalDrills": [{"x": 100, "y": 37, "depth": 2, "diameter": 3}],
                                "horizontalDrills": [],
                                "furrowMachining": {"face": "i", "depth": 8, "width": 6.7, "distance": 10},
                                "millingCubes": [],
                            },
                            "components_products": [{"id": "433", "consumption": 2}],
                        }
                    ],
                }
            ],
            "decorations": [{"id": "forno_embutir_brastemp"}],
        }

    def test_descompactar_zip_e_ignorar_ocultos(self) -> None:
        import io
        import zipfile
        from src.hellomob_parser import descompactar_hellomob_zip, parsear_projeto_hellomob
        from src.models import Central

        sample = self._sample_hellomob_data()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("24896674.json", json.dumps(sample))

        carregado = descompactar_hellomob_zip(buf.getvalue())
        origem = Central(id="20", nome="Mestre Marceneiro Dom Pedro")
        cat_origem = [
            Material(id="9541", codigo="B1", nome="MDF 18mm Branco TX", tipo=TipoMaterial.CHAPA, espessura_mm=18),
            Material(id="64221", codigo="F1", nome="Fita 0.4x22 Verde Mar", tipo=TipoMaterial.FITA, espessura_mm=0.4),
        ]
        proj = parsear_projeto_hellomob(carregado, "24896674", origem, catalogo_origem=cat_origem)

        self.assertEqual(proj.modalidade, TipoProjeto.MODULOS.value)
        self.assertEqual(len(proj.modulos), 1)
        self.assertEqual(len(proj.pecas), 1)
        # Multiplica piece.quantity (1) * module.quantidade (3)
        self.assertEqual(proj.pecas[0].quantidade, 3)
        self.assertEqual(len(proj.pecas[0].usinagens), 2)
        # Apenas IDs ativos (9541 e 64221), ignorando ocultos (376 e 38838)
        ids_usados = set(proj.materiais_utilizados_ids())
        self.assertEqual(ids_usados, {"9541", "64221"})
        self.assertEqual(proj.materiais["9541"].nome, "MDF 18mm Branco TX")

    def test_remapear_hellomob_ignora_slots_ocultos(self) -> None:
        from src.hellomob_parser import parsear_projeto_hellomob
        from src.models import Central

        sample = self._sample_hellomob_data()
        origem = Central(id="20", nome="Origem")
        proj = parsear_projeto_hellomob(sample, "24896674", origem)

        novo_chapa = Material(id="555", codigo="C555", nome="MDF Branco Destino", tipo=TipoMaterial.CHAPA, espessura_mm=18)
        novo_fita = Material(id="777", codigo="F777", nome="Fita Verde Destino", tipo=TipoMaterial.FITA, espessura_mm=0.4)
        mapa = {"9541": novo_chapa, "64221": novo_fita, "376": novo_chapa, "38838": novo_fita}

        from src.hellomob_parser import validar_materiais_hellomob_destino

        catalogo_dest = [novo_chapa, novo_fita]
        atualizado, qtd, _ = aplicar_mapeamento_no_payload(
            proj.modulos[0].payload_bruto,
            mapa,
            central_destino_id="368",
            catalogo_destino=catalogo_dest,
        )
        # Slots ativos E ocultos são remapeados/saneados para evitar TypeError reading 'description' no HelloMob Web
        self.assertEqual(qtd, 10)
        self.assertEqual(atualizado["preferences"]["c"]["corpo"]["id"], 555)
        self.assertEqual(atualizado["preferences"]["c"]["travessas"]["id"], 555)
        self.assertEqual(atualizado["preferences"]["f"]["corpo"]["id"], 777)
        self.assertEqual(atualizado["preferences"]["f"]["tamponamento"]["id"], 777)
        self.assertEqual(atualizado["hash"]["attributes"]["chapa_travessas"], 555)
        self.assertEqual(atualizado["hash"]["attributes"]["fita_tamponamento"], 777)
        self.assertEqual(atualizado["lista"][0]["board_id"], 555)
        self.assertEqual(atualizado["lista"][0]["c1_edge_id"], 777)

        aud = validar_materiais_hellomob_destino(atualizado, catalogo_dest, central_destino_id="368")
        self.assertTrue(aud["ok"], f"Esperava validação OK, obteve: {aud}")
        self.assertEqual(aud["invalidos"], [])

        # Verifica que o saneamento de slot oculto ausente na nova central escolhe fallback válido
        mapa_sem_ocultos = {"9541": novo_chapa, "64221": novo_fita}
        atualizado_fb, _, _ = aplicar_mapeamento_no_payload(
            proj.modulos[0].payload_bruto,
            mapa_sem_ocultos,
            central_destino_id="368",
            catalogo_destino=catalogo_dest,
        )
        self.assertEqual(atualizado_fb["preferences"]["c"]["travessas"]["id"], 555)
        self.assertEqual(atualizado_fb["hash"]["attributes"]["chapa_travessas"], 555)
        aud_fb = validar_materiais_hellomob_destino(atualizado_fb, catalogo_dest, central_destino_id="368")
        self.assertTrue(aud_fb["ok"], f"Esperava validação OK com fallback, obteve: {aud_fb}")

    def test_validacao_real_24896674_saneia_todos_os_modulos(self) -> None:
        real_path = Path("/working_dir/c_137ce318b01d9644/user_uploaded_files/ttl=63d/user_uploaded/24896674.json")
        if not real_path.exists():
            self.skipTest("24896674.json não disponível")
        from src.hellomob_parser import (
            aplicar_mapeamento_hellomob,
            parsear_projeto_hellomob,
            validar_materiais_hellomob_destino,
        )
        from src.models import Central

        data = json.loads(real_path.read_text(encoding="utf-8"))
        proj = parsear_projeto_hellomob(data, "24896674", Central(id="20", nome="Origem"))

        # Simula catálogo da central 368 (Senhor Marceneiro) — SEM o ID 376 nem 529
        c_branco_18 = Material(id="4064", codigo="C1", nome="MDF 18 Branco", tipo=TipoMaterial.CHAPA, espessura_mm=18)
        c_verde_18 = Material(id="62880", codigo="C2", nome="MDF 18 Verde Jade", tipo=TipoMaterial.CHAPA, espessura_mm=18)
        c_branco_6 = Material(id="4629", codigo="C3", nome="MDF 6 Branco", tipo=TipoMaterial.CHAPA, espessura_mm=6)
        f_branco = Material(id="344", codigo="F1", nome="Fita Branco", tipo=TipoMaterial.FITA, espessura_mm=0.4)
        f_verde = Material(id="46231", codigo="F2", nome="Fita Verde", tipo=TipoMaterial.FITA, espessura_mm=0.4)
        catalogo_368 = [c_branco_18, c_verde_18, c_branco_6, f_branco, f_verde]

        mapa_por_tipo = {
            (TipoMaterial.CHAPA, "9541"): c_branco_18,
            (TipoMaterial.CHAPA, "87812"): c_verde_18,
            (TipoMaterial.CHAPA, "529"): c_branco_6,
            (TipoMaterial.FITA, "319"): f_branco,
            (TipoMaterial.FITA, "64221"): f_verde,
        }
        mapa_ids = {k[1]: v for k, v in mapa_por_tipo.items()}

        for mod in proj.modulos:
            # Antes do remapeamento, módulos com IDs antigos devem falhar na validação
            remapeado, _, _ = aplicar_mapeamento_hellomob(
                mod.payload_bruto,
                mapa_ids=mapa_ids,
                central_destino_id="368",
                mapa_por_tipo=mapa_por_tipo,
                catalogo_destino=catalogo_368,
            )
            aud = validar_materiais_hellomob_destino(remapeado, catalogo_368, central_destino_id="368")
            self.assertTrue(aud["ok"], f"Módulo '{mod.nome}' ainda contém ID inválido: {aud['invalidos']}")
            self.assertEqual(aud["invalidos"], [])

            if mod.id == "torre_quente_vaos_editaveis" or mod.nome == "Torre quente editável":
                self.assertEqual(remapeado["preferences"]["c"]["travessas"]["id"], 4064)
                self.assertEqual(remapeado["hash"]["attributes"]["chapa_travessas"], 4064)
                self.assertEqual(remapeado["preferences"]["c"]["molduraprovencal"]["id"], 4629)
                self.assertEqual(remapeado["hash"]["attributes"]["chapa_molduraprovencal"], 4629)

    def test_real_24896674_json_se_disponivel(self) -> None:
        real_path = Path("/working_dir/c_137ce318b01d9644/user_uploaded_files/ttl=63d/user_uploaded/24896674.json")
        if not real_path.exists():
            self.skipTest("24896674.json não disponível")
        from src.hellomob_parser import parsear_projeto_hellomob
        from src.models import Central

        data = json.loads(real_path.read_text(encoding="utf-8"))
        proj = parsear_projeto_hellomob(data, "24896674", Central(id="20", nome="Mestre Marceneiro Dom Pedro"))
        self.assertEqual(len(proj.modulos), 15)
        self.assertEqual(len(proj.pecas), 90)
        self.assertEqual(sum(p.quantidade for p in proj.pecas), 113)
        self.assertEqual(set(proj.materiais_utilizados_ids()), {"529", "9541", "87812", "319", "64221"})



    def test_headers_por_host_e_jwt(self):
        from src.cortecloud_client import CorteCloudClient

        client = CorteCloudClient()
        # Simula token não-JWT vindo de payload de login
        client._auth_token = "nao_eh_jwt"
        client._auth_headers["authorization"] = "Bearer invalido"
        client._auth_headers_by_host["api.cortecloud.com.br"] = {
            "x-dreamfactory-session-token": "df_sess_1234567890",
            "x-dreamfactory-api-key": "df_key_abcdef123456",
        }
        client._auth_headers_by_host["next.cortecloud.com.br"] = {
            "authorization": "Bearer aaa.bbb.ccc"
        }
        hdrs_api = client._montar_headers_para_url("https://api.cortecloud.com.br/api-servicos-carpenter/services/24896674")
        self.assertEqual(hdrs_api[0].get("x-dreamfactory-session-token"), "df_sess_1234567890")
        self.assertEqual(hdrs_api[0].get("x-dreamfactory-api-key"), "df_key_abcdef123456")
        self.assertNotIn("authorization", {k.lower() for k in hdrs_api[0]})
        hdrs_next = client._montar_headers_para_url("https://next.cortecloud.com.br/api/core/boards/companies/368")
        self.assertEqual(hdrs_next[0].get("authorization"), "Bearer aaa.bbb.ccc")


if __name__ == "__main__":
    unittest.main()


class TestV26RevisaoVisualEColisao(unittest.TestCase):
    def test_sem_colisao_id_chapa_e_fita_344(self):
        import tempfile
        from pathlib import Path
        from src.cloner import ProjetoCloner
        from src.models import Central, FitaBordaAplicada, Material, Peca, Projeto, TipoMaterial
        from src.storage import MapeamentoStorage

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            storage = MapeamentoStorage(tmp_path / "mappings.json")

            origem_fita = Material(
                id="9001",
                codigo="",
                nome="Fita 0.4 x 22 mm BRANCO TEXTURIZADO PROADEC",
                tipo=TipoMaterial.FITA,
                espessura_mm=0.4,
            )
            # Mesmo ID numérico "344" para uma CHAPA e uma FITA no destino!
            destino_chapa_344 = Material(
                id="344",
                codigo="5.004.078",
                nome="MDF 15 mm CANELA CHESS 2 F ARAUCO",
                tipo=TipoMaterial.CHAPA,
                espessura_mm=15.0,
            )
            destino_fita_344 = Material(
                id="344",
                codigo="F344",
                nome="Fita 0.4 x 22 mm BRANCO REHAU",
                tipo=TipoMaterial.FITA,
                espessura_mm=0.4,
            )

            # Salva regra antiga sem campo tipo explícito (simulando compatibilidade legada)
            storage.salvar_mapeamento("368", origem_fita, destino_fita_344)
            self.assertEqual(storage.obter_mapeamento_salvo("368", origem_fita), "344")

            # Nunca deve aceitar salvar substituição cruzada fita -> chapa
            storage.salvar_mapeamento("368", origem_fita, destino_chapa_344)
            self.assertEqual(storage.obter_mapeamento_salvo("368", origem_fita), "344")

            projeto = Projeto(
                id="24896674",
                titulo="Cozinha Teste",
                central_origem=Central(id="10", nome="Origem"),
                materiais={"9001": origem_fita},
                pecas=[
                    Peca(
                        id="p1",
                        quantidade=1,
                        comprimento_mm=500,
                        largura_mm=300,
                        material_id="9001",
                        fitas=FitaBordaAplicada(c1_material_id="9001"),
                    )
                ],
            )
            cloner = ProjetoCloner(storage=storage, pasta_exports=tmp_path / "exports")
            # Catalogo coloca fita primeiro e chapa depois para garantir que dict por id sobrescreveria
            catalogo = [destino_fita_344, destino_chapa_344]
            novo, rel = cloner.clonar(
                projeto_origem=projeto,
                central_destino=Central(id="368", nome="Senhor Marceneiro"),
                catalogo_destino=catalogo,
            )
            info = rel.mapeamentos_aplicados["9001"]
            self.assertEqual(info["tipo"], "fita")
            self.assertEqual(info["destino"], "Fita 0.4 x 22 mm BRANCO REHAU")
            self.assertEqual(novo.materiais["344"].tipo, TipoMaterial.FITA)

    def test_revisao_em_lote_e_swatches(self):
        import tempfile
        from pathlib import Path
        from src.cloner import CloneCanceladoError, ProjetoCloner
        from src.models import Central, Material, Projeto, TipoMaterial
        from src.storage import MapeamentoStorage, ServicosCapturadosStorage
        from src.swatches import resolver_cor_hex

        chapa_verde = Material(id="1", codigo="", nome="MDF MATT 18 mm VERDE MAR 2 F EUCATEX", tipo=TipoMaterial.CHAPA, espessura_mm=18.0)
        chapa_branca = Material(id="2", codigo="", nome="MDF 18 mm BRANCO TEXTURIZADO", tipo=TipoMaterial.CHAPA, espessura_mm=18.0)
        chapa_madeira = Material(id="3", codigo="", nome="MDF Madeiral vert 2F Arauco", tipo=TipoMaterial.CHAPA, espessura_mm=18.0)

        self.assertEqual(resolver_cor_hex(chapa_verde), "#8FA395")
        self.assertEqual(resolver_cor_hex(chapa_branca), "#F4F4F2")
        self.assertEqual(resolver_cor_hex(chapa_madeira), "#8D5F3C")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            hist = ServicosCapturadosStorage(tmp_path / "captured.json")
            reg = hist.registrar({"titulo": "Cozinha Clone", "central_destino_nome": "Senhor Marceneiro"})
            self.assertEqual(hist.listar()[0]["status"], "pendente")
            self.assertTrue(hist.marcar_status(reg["id"], "criado"))
            self.assertEqual(hist.obter(reg["id"])["status"], "criado")
            self.assertTrue(hist.remover(reg["id"]))
            self.assertEqual(len(hist.listar()), 0)

            storage = MapeamentoStorage(tmp_path / "mappings.json")
            cloner = ProjetoCloner(storage=storage, pasta_exports=tmp_path / "exports")
            from src.models import Peca
            projeto = Projeto(
                id="p100",
                titulo="Teste Lote",
                central_origem=Central(id="1", nome="Origem"),
                materiais={"1": chapa_verde},
                pecas=[Peca(id="pc1", quantidade=1, comprimento_mm=400, largura_mm=300, material_id="1")],
            )
            with self.assertRaises(CloneCanceladoError):
                cloner.clonar(
                    projeto_origem=projeto,
                    central_destino=Central(id="2", nome="Destino"),
                    catalogo_destino=[chapa_madeira],
                    resolver_em_lote=lambda itens, cat, dest: None,
                )
