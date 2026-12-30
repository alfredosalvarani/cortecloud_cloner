# Manual do Usuário — CorteCloud Cloner (`v0.1.0-beta`)

Este guia mostra como instalar, conectar e clonar um projeto de **Serviço com Módulos (HelloMob Web)** de uma central do CorteCloud para outra.

---

## 1. Instalação

1. Baixe ou extraia os arquivos do **CorteCloud Cloner** em uma pasta no seu computador.
2. No **Windows**, dê um duplo clique em `instalar.bat`.  
   No **Linux/macOS**, execute `./instalar.sh`.
3. Aguarde a instalação das dependências Python e do navegador Chromium usado pelo app em segundo plano.

---

## 2. Como abrir o programa

- **Uso normal (recomendado):**
  ```bash
  python main.py
  ```
  O navegador roda em segundo plano (invisível). Quando o login termina, o foco volta automaticamente para a janela do **CorteCloud Cloner**.

- **Modo debug (para investigar erros ou capturar tráfego):**
  ```bash
  python main.py --debug
  ```
  Exibe o navegador visível e mostra o botão **Salvar Debug Rede**.

- **Modo demonstração (sem login):**
  ```bash
  python main.py --demo
  ```

---

## 3. Passo a passo para clonar um projeto

### Passo 1 — Conectar ao CorteCloud
1. Digite seu **e-mail** e **senha** do CorteCloud.
2. (Opcional) Marque **Salvar usuário/senha** para não precisar digitar novamente. Os dados ficam criptografados localmente.
3. Clique em **Conectar** e aguarde o botão mudar para **Conectado** e o log informar que projetos e centrais foram carregados.

### Passo 2 — Escolher projeto de origem e central de destino
1. Em **Tipo de projeto**, mantenha **Serviço com Módulos**.
2. Em **Projeto**, selecione o serviço que deseja clonar.
3. Em **Central Destino**, selecione a nova central onde o projeto será criado.
   - Se a central tiver vínculo pendente, marque **Mostrar centrais com vínculo pendente**.
4. (Opcional) Caso já tenha baixado o `.json` ou `.json.zip` do HelloMob manualmente, use **Usar .json/.zip local**.

### Passo 3 — Extrair e revisar materiais
1. Clique em **Extrair e Revisar Materiais para Nova Central**.
2. Se houver chapas ou fitas sem correspondência exata na nova central, abrirá a janela **Revisão de Materiais**:
   - **Chapas (MDF / MDP)** aparecem primeiro.
   - Ao trocar a cor de uma chapa, o app sugere automaticamente fitas da mesma família de cor (marcadas com **`[Sug.]`** no dropdown).
   - Use o botão **Filtrar** para buscar por nome, marca, espessura ou código.
   - Marque **Lembrar** para que o app reaproveite sua escolha nos próximos clones para essa central.
3. Clique em **Prosseguir**. O app fará automaticamente:
   - a substituição de chapas e fitas em `preferences`, `hash.attributes` e `lista[]`;
   - o saneamento de slots ocultos (`ocultar: true`) que tinham IDs da central antiga;
   - a validação final conferindo se todos os materiais existem na nova central.

### Passo 4 — Criar o serviço na nova central
1. Ao final da clonagem, aparecerá o resumo do serviço (também disponível na aba **Serviços Capturados**).
2. Clique em **Criar na central** e confirme.
3. O app mudará automaticamente para a aba **Clonar Serviço** para que você acompanhe o progresso e o log em tempo real até aparecer:
   ```text
   Serviço #<ID> criado e salvo com sucesso! https://marceneiro.cortecloud.com.br/#/hellomobweb/<ID>
   ```

---

## 4. Como conferir se as peças estão idênticas

Você **não precisa clicar em "Gerar peças"** no CorteCloud para conferir o clone.

1. Vá na aba **Serviços Capturados**.
2. No card do serviço clonado, clique em **Comparar peças**.
3. Se você estiver conectado, o app baixa automaticamente o `.json.zip` da origem e o do serviço criado na nova central.
4. Uma tabela será exibida comparando todas as peças:
   - **`✓` (verde):** dimensões, quantidade, função, lados de fita (`C1/C2/L1/L2`) e usinagens batem 100%.
   - **`✗` (vermelho):** há alguma divergência.
   - Marque **Mostrar somente divergências** para filtrar rapidamente.

---

## 5. Perguntas frequentes e solução de problemas

### Por que no "Visualizar ambiente" os módulos aparecem com uma ampulheta?
Na tela **Visualizar ambiente**, o HelloMob Web carrega a malha 3D pré-compilada (`.hash.zip`) de cada módulo. Serviços recém-criados pela API ainda não têm essas malhas no servidor. Ao abrir um módulo individualmente no editor e clicar em **Salvar**, o CorteCloud gera a malha e a miniatura com as novas texturas.

### Um módulo ficou carregando indefinidamente ao abrir
Certifique-se de estar usando a versão **`0.1.0-beta`** ou superior e refaça a clonagem. Versões antigas mantinham IDs de chapas ocultas (`ocultar: true`) da central de origem, o que causava erro de carregamento no HelloMob Web.

### As fitas aparecem com ícone de imagem quebrada
Refaça a clonagem na versão **`0.1.0-beta`** ou superior (ela lê corretamente o campo `textureFileName` da API de fitas e limpa qualquer textura inválida de catálogos antigos).

### Quero clonar o mesmo projeto para outra central
Na aba **Serviços Capturados**, clique em **Trocar central**, escolha a nova central de destino e repita a revisão de materiais.

### Onde ficam salvos os meus dados locais?
- Mapeamentos de materiais, histórico e snapshots exportados ficam na pasta `data/` dentro do projeto.
- Nunca publique a pasta `data/` nem arquivos `.har` em repositórios públicos no GitHub.
