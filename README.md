# MuGayaBot — Vercel hosting

Magadh University UG marksheet download Telegram bot (@MuGayaBot).
Free hosting: Vercel (bot webhook) + Upstash Redis free (chhoti si memory).

## Deploy karne ke steps

### 1. GitHub par code daalo
- GitHub par naya repository banao (private bhi chalega).
- Is folder ki saari files repo me upload karo.
- **Bot token kabhi GitHub par mat daalna.** Token sirf Vercel ke
  Environment Variables me jayega.

### 2. Vercel par deploy karo
- vercel.com par "Add New Project" -> apna GitHub repo chuno -> Deploy.
- Region pehle se Mumbai (bom1) set hai, taaki magadhonline.in ko
  Indian IP mile aur portal jawab de.

### 3. Environment Variables daalo
Vercel Project -> Settings -> Environment Variables me ye daalo,
fir "Redeploy" karo:

| Naam | Value |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | BotFather wala bot token |
| `SETUP_SECRET` | koi bhi lamba random word (jaise `mugaya-setup-9842`) |
| `UPSTASH_REDIS_REST_URL` | Upstash Redis ka REST URL (optional, neeche dekho) |
| `UPSTASH_REDIS_REST_TOKEN` | Upstash Redis ka REST token (optional) |

Upstash optional hai lekin recommended hai: upstash.com par free Redis
database banao, uske REST URL aur token yahan daal do. Isse captcha
flow aur 10-per-day limit hamesha sahi chalegi. Bina Upstash ke bot
function ki memory use karega, jo kabhi-kabhi reset ho sakti hai.

### 4. Webhook chalu karo (ek baar)
Browser me ye kholo (apna project URL aur apna SETUP_SECRET lagao):

```
https://<tumhara-project>.vercel.app/api/webhook?setup=<SETUP_SECRET>
```

"Webhook set" dikhna chahiye. Bas, bot ab Vercel se chalega.

### 5. Test karo
Telegram me @MuGayaBot kholo:
1. Start -> session buttons
2. 2023-27 -> Sem-III -> registration + roll -> marksheet PDF
3. 2025-29 -> Sem-I -> captcha photo -> code -> PDF

### 6. Muse ko batao
Vercel wala URL Muse ko bhej do. Muse:
- purana Muse-server wala bot band kar dega (taaki dono na ladein),
- verify karega ki magadhonline.in Vercel se jawab de raha hai,
- kuch gadbad ho to yahin se theek karega.

## Files
- `api/webhook.py` — bot ka main function (Telegram webhook)
- `api/_portal.py` — magadhonline portal se marksheet laane ka code
- `api/_pdfgen.py` — saaf marksheet PDF banane ka code
- `vercel.json` — Mumbai region + 60 second function time
- `requirements.txt` — Python libraries

## Rules jo bot follow karta hai
- Sirf UG marksheet download; 4 session (2023-27 se 2026-30)
- Button-only menu, koi command nahi
- Free; ek student ek din me 10 marksheet tak
- Registration/Roll number save nahi hote
