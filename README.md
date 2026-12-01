# Obědář

Picks canteen meals for you from the Charles University canteen site
(kam-septim-fe.is.cuni.cz) and orders them. A language model ranks each day's menu by your
taste and the prices. A Discord bot shows every dish it chose from, and lets you correct,
change or cancel the order. Corrections are remembered and used in later picks.

> Unofficial, not affiliated with the university. It spends real money from your canteen
> account. It only proposes until you turn on `auto_order`.

## What you need

- A canteen account that logs in with a **username and password**, with some balance
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- A Discord account with a server of your own (free, the **+** button in Discord)
- A language model: one on your computer, or an API key for another

## Set up

```sh
uv sync
uv run obedar setup
```

The wizard takes about ten minutes. It explains each step, checks what you enter and saves
only what works. Run it again any time; Enter keeps what is already saved.

### 1. Canteen login

The username and password for the canteen site's own login form. It is **not your CAS
login**, and the site never shows you the password. If you don't know it, ask KaM to tell you
or reset it (contact on the site).

Then **change it to one of your own**: log in on the site, open your profile and change the
password there. You need the old one. Whoever knows your password can order and cancel for
you, so do this before you use the bot.

### 2. Language model

**On your own computer (default, free and private)**

1. Install [Ollama](https://ollama.com).
2. Download a model:

   | Model | Download | Choose it for |
   |---|---|---|
   | `gemma4:e4b` | 6.6 GB | Default, a computer with 16 GB of memory |
   | `qwen3.5:9b` | 6.6 GB | An alternative of the same size |
   | `qwen3.5:4b` | 3.3 GB | A computer with 8 GB of memory |
   | `gemma4:12b` | 7.7 GB | A graphics card with 12 GB or more |

   ```sh
   ollama pull gemma4:e4b
   ```
3. Press Enter in the wizard when it asks for the address.

Sizes are the smallest variants in the [Ollama library](https://ollama.com/library) in
December 2026. The models were chosen by size and language support, and have not been
compared on this task. Rank a few days and let `obedar evaluate --model …` tell you which
one knows your taste best. Without a graphics card a pick can take minutes.

**Any other OpenAI-compatible API**

Enter its address, for example `https://api.example.com/v1`, and your key. Dish names,
prices, your preferences and your rankings are then sent to that service. Your name, login
and account data are not.

### 3. Discord bot

1. Open [discord.com/developers/applications](https://discord.com/developers/applications)
   and choose **New Application**. Any name will do.
2. Open **Bot**, choose **Reset Token**, and copy the token. No privileged intents are needed.
3. Turn off **Public Bot**, so nobody else can add your bot.
4. Paste the token into the wizard and open the invite link it prints.
5. Choose a channel from the list, best one only you can see. If the channel is private, add
   the bot under Edit Channel > Permissions first.

The wizard finds your Discord ID itself. Only you can use the buttons. Anyone with the token
controls the bot, so keep it secret. Reset it on the same page if it leaks.

### 4. Days and canteens

Pick a canteen for each weekday you eat there.

### Then

Describe your taste in `~/.config/obedar/preferences.md` and start the bot:

```sh
uv run obedar bot
```

Ranking a few real days in `rankings.toml` helps the picks most. Check them with
`uv run obedar evaluate`. It calls the model once per ranked day.

## Using it in Discord

| Control | What it does |
|---|---|
| I'd rather have… | Choose another dish, then order it, or only remember it |
| 👍 Good pick | Remembers that the pick was right |
| Order / change | Orders the marked dish, or the best one if nothing is ordered |
| Cancel order | Asks first, then cancels while the site allows it |

Changing an order cancels the old one before placing the new one. If the new dish is refused
in between, the old one is ordered again. If that is not possible, the bot says so.

## Troubleshooting

| Problem | Fix |
|---|---|
| "login is blocked after a rejection" | Fix the password with `obedar setup`, or test it with `obedar login` |
| "429 Too Many Requests" | The model is busy. The bot waits and retries by itself |
| "interaction failed" in Discord | The bot is not running, or two bots use the same token |
| No message for a day | Its menu is not published yet. The bot checks every few hours |

## Run it all the time (Linux with systemd)

```sh
deploy/install-service.sh                   # login stays in a file only you can read
deploy/install-service.sh --encrypt-login   # or: encrypted by systemd
```

With `--encrypt-login` the plain file is deleted, so only the service can log in. To change
the login, run `obedar setup` and then the installer again. `setup` calls the login missing
until you enter it.

Encryption protects a copied file. It does not protect against root or someone with the
whole disk. Run only one bot per Discord token.

## Settings

Everything is in `~/.config/obedar/config.toml`: days and canteens, price cap, banned words,
model, and `auto_order`. Restart the bot after a change.

## Safeguards

- Only the Discord owner's clicks count.
- Nothing dearer than `max_price` or your balance, and at most one order per day.
- An order is sent once, never retried, and checked against your order list.
- When the site asks for a confirmation, it stops instead of overriding it.
- It never tops up your account.
- A rejected login is not tried again until you run `obedar login`, so it cannot lock the
  account.

## Commands

| Command | What it does |
|---|---|
| `obedar setup` | Asks for settings and secrets, and checks them |
| `obedar login` | Tests the login and lifts a block |
| `obedar menu` | Prints menus and your orders as JSON |
| `obedar rank` | Predicts your ranking for given days |
| `obedar evaluate` | Tests the picker on your own rankings |
| `obedar order` | Checks one order, and places it with `--place` |
| `obedar bot` | Runs the Discord bot |

## Development

```sh
uv run python -m pytest
uv run ruff check && uv run pyright src
```

## License

[MIT](LICENSE)
