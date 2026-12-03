# Editor MADE

Editor de vídeo pessoal das marcas **MADE Sports**, **MADE Studio** e **MADE Cast**, usado pelo navegador
(computador ou celular). Você sobe os takes brutos, descreve a edição em texto e recebe os vídeos prontos.

## O que ele faz

- Upload direto do navegador, em partes (aguenta arquivos 4K de vários GB e quedas de conexão).
- Análise dos takes: trocas de cena, movimento, volume, silêncios e fala transcrita palavra por palavra.
- Montagem por IA (Claude) a partir do seu pedido: gancho nos 2 primeiros segundos, cortes no ritmo,
  câmera lenta, punch-in, vários cortes curtos de um vídeo longo, ideias para as próximas gravações.
- Saída em 9:16, 16:9, 1:1 e 4:5, com legenda animada, texto de gancho, logo, trilha (abaixa sozinha
  quando alguém fala) e vinheta no final.
- "Quer ajustar?": peça mudanças em texto e ele gera uma nova versão sem reprocessar tudo.

## Como está organizado

| Peça | Onde roda | Arquivo |
|---|---|---|
| Site + API | Modal (liga sob demanda) | `made_editor/web.py`, `made_editor/static/` |
| Motor de edição (FFmpeg) | Modal, máquina de 8 núcleos só durante a edição | `made_editor/engine/`, `made_editor/worker.py` |
| Arquivos | Cloudflare R2 | `made_editor/storage.py` |
| Transcrição | Whisper large-v3-turbo rodando no próprio Modal (ou Groq, se houver chave) | `made_editor/engine/transcribe.py` |
| Roteiro da montagem | Claude (API da Anthropic) | `made_editor/engine/planner.py` |
| Kits das marcas | Repositório (cores/fontes/tom) + R2 (logo, vinheta, trilhas) | `made_editor/brands/*.json` |

Sem a chave da Anthropic o editor ainda funciona, mas escolhe os trechos só por energia (movimento e som),
sem seguir o pedido em texto. A chave da Groq é opcional: sem ela, a transcrição roda no próprio Modal.

## Colocar no ar (uma vez)

1. **Cloudflare R2** (armazenamento)
   - Crie a conta em cloudflare.com, ative o R2 e crie um bucket, por exemplo `editor-made`.
   - Em *R2 > Manage API tokens*, crie um token com permissão *Object Read & Write* nesse bucket.
     Anote: Account ID, Access Key ID e Secret Access Key.
   - No bucket, em *Settings > CORS policy*, cole:
     ```json
     [{"AllowedOrigins": ["https://SEU-USUARIO--editor-made-web.modal.run"],
       "AllowedMethods": ["GET", "PUT", "HEAD"], "AllowedHeaders": ["*"],
       "ExposeHeaders": ["ETag"], "MaxAgeSeconds": 3600}]
     ```
     (troque o endereço pelo que o Modal mostrar no passo 4).
   - Opcional: em *Object lifecycle rules*, apague `uploads/` depois de 30 dias para não pagar
     armazenamento de takes antigos.
2. **Chaves de IA**
   - Anthropic: console.anthropic.com > API Keys.
   - Groq (opcional, só se quiser a transcrição fora do Modal): console.groq.com > API Keys.
3. **Modal** (onde o site e o motor rodam)
   - Crie a conta em modal.com. No computador: `pip install modal` e `modal setup`.
   - Crie o segredo com todas as chaves:
     ```bash
     modal secret create editor-made \
       R2_ACCOUNT_ID=... R2_ACCESS_KEY_ID=... R2_SECRET_ACCESS_KEY=... R2_BUCKET=editor-made \
       ANTHROPIC_API_KEY=... \
       APP_PASSWORD='uma-senha-forte' APP_SECRET="$(python -c 'import secrets;print(secrets.token_hex(32))')"
     ```
   Pelo navegador: modal.com > Secrets > Create new secret > Custom, com os mesmos nomes e valores.
4. **Publicar**: `modal deploy modal_app.py`, ou pelo GitHub sem terminal: crie os segredos
   `MODAL_TOKEN_ID` e `MODAL_TOKEN_SECRET` (Modal > Settings > API Tokens) em
   Settings > Secrets and variables > Actions do repositório e rode Actions > "Publicar no Modal". O endereço do site aparece no final
   (algo como `https://SEU-USUARIO--editor-made-web.modal.run`). Coloque esse endereço no CORS do R2.
5. Abra o site, entre com a senha, vá em **Marcas** e envie logo, vinheta e trilhas da MADE Sports.

Para atualizar depois de mudanças no código, basta rodar `modal deploy modal_app.py` de novo.

## Testar localmente

```bash
pip install -r requirements.txt "moto[server]"
moto_server -p 5055 &           # imita o R2
export S3_ENDPOINT=http://127.0.0.1:5055 R2_ACCESS_KEY_ID=test R2_SECRET_ACCESS_KEY=test \
       R2_BUCKET=made S3_REGION=us-east-1 APP_PASSWORD=teste COOKIE_SECURE=0
python -c "import boto3,os;c=boto3.client('s3',endpoint_url=os.environ['S3_ENDPOINT'],region_name='us-east-1');c.create_bucket(Bucket='made');c.put_bucket_cors(Bucket='made',CORSConfiguration={'CORSRules':[{'AllowedOrigins':['*'],'AllowedMethods':['GET','PUT','HEAD'],'AllowedHeaders':['*'],'ExposeHeaders':['ETag']}]})"
python dev.py                   # http://localhost:8000
```

Só o motor, pela linha de comando:

```bash
python -m made_editor.cli take1.mp4 take2.mp4 --brand made-sports \
  --instruction "Reels de 30s, abre com a largada" --formats 9:16,16:9 --logo logo.png --out saida
```

Testes: `python -m pytest tests`.
