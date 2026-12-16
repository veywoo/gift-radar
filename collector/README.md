# Gift Radar MTProto collector

Self-hosted Telegram MTProto listener and JSON API. It records only MessageActionStarGiftUnique service messages whose upgrade flag is true. Transfers, resales, crafts and merely-upgradable gifts are excluded.

## Coverage limitation
This is not a global Telegram feed. MTProto only delivers messages visible to the Telegram account whose session is connected. WATCH_ALL_DIALOGS=true monitors all dialogs visible to that account; WATCH_DIALOGS can restrict collection to selected usernames or numeric peer IDs.

Important: the MTProto MessageActionStarGiftUnique payload contains the original gift sender (from_id) and recipient (peer), but no dedicated field identifying the person who initiated/paid for the upgrade. The service-message sender is not safe to treat as the upgrader. Therefore this first backend version records the actual upgrade event and gift number, but leaves upgrader blank rather than displaying a potentially wrong username. A reliable username requires a separately verified source or a Telegram update context that unambiguously identifies the actor.

On startup the collector backfills up to 36 hours of service-message history, up to 500 latest messages per accessible dialog, then listens continuously. SQLite retains only the latest 36 hours.

## Deploy
1. Create Telegram API credentials at https://my.telegram.org.
2. Deploy this folder as a Docker web service and mount a persistent volume at /data. Expose port 8000.
3. Set API_ID, API_HASH, WATCH_ALL_DIALOGS=true, DATABASE_PATH=/data/upgrades.sqlite3, TELEGRAM_SESSION_FILE=/data/telegram.session and CORS_ORIGINS=https://veywoo.github.io.
4. Create a Telegram StringSession in a trusted terminal using the login snippet below. Save it as the host secret TELEGRAM_SESSION. Never commit it.
5. Check /health; collector_connected must be true. Feed: /api/upgrades?hours=36.

## Create Telegram session
Install dependencies, then run this script as login.py after setting API_ID and API_HASH in your shell:

    import asyncio, os
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    async def main():
        c = TelegramClient(StringSession(), int(os.environ["API_ID"]), os.environ["API_HASH"])
        await c.start()
        print("TELEGRAM_SESSION=" + c.session.save())
        await c.disconnect()
    asyncio.run(main())

Run python login.py, enter your own phone number and Telegram login code, then copy the printed session string into your host's secret settings. Keep it private and delete it from terminal history/output.

## Website
Set window.GIFT_RADAR_API_BASE to the deployed service origin before the website main script. The website can then fetch /api/upgrades?hours=36. Do not put Telegram credentials in browser code.
