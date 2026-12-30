# CorteCloud Cloner `v0.1.0-beta`

Ferramenta desktop (Python + CustomTkinter + Playwright) para **clonar projetos de marcenaria com módulos (HelloMob Web) entre diferentes centrais do CorteCloud**, preservando dimensões, peças, usinagens e fitagem — com substituição assistida de chapas e fitas de borda, validação automática antes do envio e comparador visual de peças.

> **Manual completo:** consulte [`MANUAL_DO_USUARIO.md`](MANUAL_DO_USUARIO.md) para o passo a passo ilustrado de uso e solução de problemas.

---

## Principais funcionalidades

- **Extração direta via API (HelloMob `.json.zip`):** lê todos os módulos, submódulos, peças (`lista[]`), fitas e usinagens do serviço de origem sem precisar abrir o editor 3D.
- **Revisão visual de materiais (chapas e fitas):** compara lado a lado com swatches de cor, sugere automaticamente fitas compatíveis com a chapa escolhida (`[Sug.]`), separa IDs por tipo `(TipoMaterial, id)` (evitando colisão entre chapas e fitas com o mesmo ID numérico) e salva substituições recorrentes.
- **Saneamento de slots ocultos e texturas:** corrige slots com `ocultar: true` que mantêm IDs da central antiga (evitando travamento `TypeError: Cannot read properties of undefined (reading 'description')` no HelloMob Web) e lê `textureFileName` corretamente nas fitas da API.
- **Validação antes de salvar:** confere todas as referências de chapas e fitas gravadas (`preferences`, `hash.attributes` e `lista[]`) contra o catálogo da central de destino antes do envio.
- **Criação direta na nova central:** cria o serviço (`POST /api-servicos-carpenter/moduli/project`), inicializa pastas S3, envia `{id}.json.zip` (`POST /hellomob-full/{id}.json.zip`), registra cliente/ambiente e vincula o snapshot (`PATCH /db-servicos/_table/services/{id}`).
- **Comparador visual de peças (`✓` / `✗`):** compara todas as peças entre a origem e o serviço criado na nova central (sem precisar clicar em **Gerar peças**), destacando em verde (`✓`) o que bate e em vermelho (`✗`) qualquer divergência.
- **Credenciais criptografadas localmente:** opção de lembrar e-mail/senha de forma criptografada na pasta do usuário.

---

## Status do projeto (o que funciona vs. o que falta)

### ✅ Testado e funcionando
- **Serviço com Módulos (HelloMob Web):**
  - Listagem de projetos e centrais vinculadas.
  - Extração completa do snapshot `.json.zip` (direto pela API ou via arquivo local).
  - Substituição assistida de chapas e fitas com memória de mapeamento por central.
  - Saneamento de slots ocultos e texturas (`texture` em chapas e `textureFileName` em fitas).
  - Criação direta do novo serviço na central de destino e vinculação do snapshot.
  - Abertura individual dos módulos no editor 3D do HelloMob Web.
  - Comparação visual de peças entre origem e destino (`✓` / `✗`).

### 🚧 Em desenvolvimento / pendente de testes
- **Outros tipos de serviço:**
  - *Serviço completo* (avulso / peças soltas sem módulos HelloMob): fluxo automático via API ainda não implementado (há apenas gerador TSV para colagem manual).
  - *Tiras Full*: não testado nem automatizado para clonagem direta.
- **Visualizar ambiente (malhas 3D e miniaturas):**
  - O ambiente (`cozinha`, etc.) e os módulos são clonados corretamente, porém o HelloMob Web exibe os módulos no **Visualizar ambiente** a partir das malhas compiladas (`.hash.zip` em `hellomob-hash/{id}/{uuid}.hash.zip`) e miniaturas (`.png`). Até que cada módulo seja aberto e salvo uma vez na nova central (ou que a cópia/recompilação de `.hash.zip` seja implementada), eles aparecem com ícone de ampulheta nessa tela.
- **Empacotamento executável (`.exe`):**
  - Atualmente executado via Python; geração de executável Windows via PyInstaller é um próximo passo planejado.
- **Modo CLI (`--cli`):**
  - Existe a estrutura básica de linha de comando, mas o fluxo completo mais testado é a interface gráfica (GUI).

---

## Download do Instalador (sem precisar instalar Python)

Na aba **Releases** do repositório no GitHub, baixe uma das opções geradas automaticamente a cada atualização na branch `main`:

- **`CorteCloudCloner-Setup-<versão>.exe`** — instalador Windows completo (cria atalho no Menu Iniciar, opção de atalho na Área de Trabalho e desinstalador).
- **`CorteCloudCloner-Windows-Portable-v<versão>.zip`** — versão portátil (basta extrair e executar `CorteCloudCloner.exe`).

> Na primeira execução em um PC sem Playwright/Chromium instalado, pode ser necessário instalar o navegador Chromium uma única vez (`playwright install chromium`).

### Gerar o instalador localmente (Windows)
```bat
build_windows.bat
```
Requer Python 3.10+ e, para gerar o instalador `Setup.exe`, o [Inno Setup 6](https://jrsoftware.org/isinfo.php).

---

## Requisitos

- **Python 3.10+**
- **Playwright + Chromium** (instalado automaticamente pelos scripts de instalação)
- **Windows**, **Linux** ou **macOS** (ícone nativo da barra de tarefas configurado para Windows via `AppUserModelID`)

---

## Instalação

### Windows
```bat
instalar.bat
```

### Linux / macOS
```bash
chmod +x instalar.sh
./instalar.sh
```

### Manual
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

---

## Como executar

```bash
# Modo normal (navegador oculto / segundo plano)
python main.py

# Modo debug (abre o navegador visível e habilita o botão "Salvar Debug Rede")
python main.py --debug

# Modo demonstração offline (dados fictícios, sem acessar sua conta)
python main.py --demo

# Ver versão
python main.py --version

# Modo terminal (experimental)
python main.py --cli
```

---

## Estrutura do projeto

```text
.
├── main.py                        # Ponto de entrada (CLI/GUI, flags e AppUserModelID)
├── assets/
│   ├── cloner.ico                 # Ícone multi-resolução (barra de tarefas Windows)
│   └── cloner.png                 # Ícone PNG (cross-platform)
├── config/
│   └── selectors.json             # Seletores de navegação e endpoints
├── src/
│   ├── __init__.py                # Versão atual (__version__ = "0.1.0-beta")
│   ├── gui.py                     # Interface CustomTkinter, revisão visual e comparador
│   ├── cli.py                     # Interface de linha de comando (Rich)
│   ├── cloner.py                  # Orquestrador de clonagem, mapeamento e validação
│   ├── cortecloud_client.py       # Cliente Playwright + APIs REST/DreamFactory do CorteCloud
│   ├── hellomob_parser.py         # Parser, remapeador, saneamento de ocultos e comparador
│   ├── material_matcher.py        # Similaridade inteligente de chapas e fitas
│   ├── models.py                  # Dataclasses tipadas (Central, Material, Modulo, Peca, Projeto)
│   ├── module_replay.py           # Utilitário recursivo de substituição e pacote de replay
│   ├── storage.py                 # Persistência de mapeamentos, histórico e export JSON/TSV
│   ├── swatches.py                # Resolução de cores hex para swatches visuais
│   └── credentials.py             # Armazenamento criptografado local de credenciais
├── tests/
│   └── test_matcher_and_cloner.py # Testes unitários automatizados
├── MANUAL_DO_USUARIO.md           # Guia passo a passo para usuários finais
├── README.md
└── requirements.txt
```

---

## Testes

```bash
python -m unittest discover -s tests -v
```

---

## Segurança e privacidade

- Suas credenciais, mapeamentos salvos, histórico e snapshots exportados ficam **exclusivamente na sua máquina** (pasta `data/` e pasta do usuário), nunca enviados a terceiros.
- O arquivo `.gitignore` já bloqueia `data/`, arquivos `.har`, `credentials.enc` e logs de debug para evitar vazamento acidental ao subir no GitHub.
