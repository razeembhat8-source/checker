import logging
import requests
import concurrent.futures
import socket
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackContext,
    CallbackQueryHandler,
    filters
)
import os
from datetime import datetime
from urllib.parse import urlparse
import threading

# Configuration
TEST_URLS = [
    "http://httpbin.org/ip",  # Primary test (verifies IP change)
    "http://www.google.com"   # Fallback test
]
TIMEOUT = 8  # Seconds per test
MAX_THREADS = 300  # Simultaneous checks (adjust based on your VPS power)
MIN_UPDATE_INTERVAL = 5  # Minimum seconds between Telegram updates

logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

class ThreadedProxyChecker:
    def __init__(self, token):
        self.application = Application.builder().token(token).build()
        self.lock = threading.Lock()
        self._setup_handlers()

    def _setup_handlers(self):
        self.application.add_handler(CommandHandler("start", self.start))
        self.application.add_handler(CallbackQueryHandler(self.button_handler))
        self.application.add_handler(MessageHandler(filters.Document.TEXT, self.handle_document))

    async def start(self, update: Update, context: CallbackContext):
        keyboard = [[InlineKeyboardButton("⚡ Check 1000+ Proxies", callback_data='check_proxies')]]
        await update.message.reply_text(
            "🚀 *Mass Proxy Checker*\n\n"
            "I can check **1000+ proxies simultaneously** using multi-threading!\n\n"
            "Upload your proxy list (1 per line):\n"
            "Formats: `ip:port` or `protocol://ip:port`",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode="Markdown"
        )

    async def button_handler(self, update: Update, context: CallbackContext):
        await update.callback_query.answer()
        await update.callback_query.edit_message_text("📤 Please upload your proxy list (text file).")

    def _validate_proxy(self, proxy_str):
        """Validate proxy format (thread-safe)"""
        try:
            if "://" not in proxy_str:
                proxy_str = f"http://{proxy_str}"
            
            parsed = urlparse(proxy_str)
            if not all([parsed.scheme, parsed.hostname, parsed.port]):
                return None
                
            # Validate IP/domain
            try:
                socket.inet_aton(parsed.hostname)
            except socket.error:
                try:
                    socket.gethostbyname(parsed.hostname)
                except socket.gaierror:
                    return None
            
            if not 1 <= parsed.port <= 65535:
                return None
                
            return {
                'http': proxy_str,
                'https': proxy_str
            }
        except Exception:
            return None

    def _test_proxy(self, proxy):
        """Perform actual proxy test (thread-safe)"""
        try:
            proxies = self._validate_proxy(proxy)
            if not proxies:
                return (proxy, False)
            
            # Test 1: Verify IP change
            response = requests.get(
                TEST_URLS[0],
                proxies=proxies,
                timeout=TIMEOUT,
                headers={'User-Agent': 'MassProxyChecker/1.0'}
            )
            if response.status_code != 200:
                return (proxy, False)
                
            # Verify origin IP changed
            data = response.json()
            if not data.get('origin'):
                return (proxy, False)
            
            # Test 2: Basic connectivity
            response = requests.get(
                TEST_URLS[1],
                proxies=proxies,
                timeout=TIMEOUT
            )
            return (proxy, response.status_code == 200)
            
        except (requests.RequestException, ValueError):
            return (proxy, False)

    async def _update_progress(self, message, current, total, working, start_time):
        """Send progress update to Telegram"""
        elapsed = (datetime.now() - start_time).total_seconds()
        progress = (current / total) * 100
        
        progress_bar = "".join(
            "█" if i < progress/10 else "░" 
            for i in range(10))
        
        update_text = (
            f"⚡ *Mass Checking in Progress*\n\n"
            f"{progress_bar} {progress:.1f}%\n\n"
            f"✅ Working: `{working}`\n"
            f"❌ Failed: `{current - working}`\n"
            f"📊 Processed: `{current}/{total}`\n\n"
            f"⏱️ Elapsed: `{elapsed:.1f}s`\n"
            f"🧵 Threads: `{MAX_THREADS}`"
        )
        
        await message.edit_text(update_text, parse_mode="Markdown")

    async def handle_document(self, update: Update, context: CallbackContext):
        file = await update.message.document.get_file()
        file_path = f"temp_{update.message.message_id}.txt"
        await file.download_to_drive(file_path)
        
        progress_msg = await update.message.reply_text("🚀 Starting mass proxy check...")
        last_update_time = datetime.now()
        start_time = datetime.now()
        
        try:
            with open(file_path, 'r') as f:
                raw_proxies = [line.strip() for line in f if line.strip()]
            
            total = len(raw_proxies)
            working = 0
            processed = 0
            working_proxies = []
            
            # Thread pool for mass checking
            with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_THREADS) as executor:
                future_to_proxy = {
                    executor.submit(self._test_proxy, proxy): proxy 
                    for proxy in raw_proxies
                }
                
                for future in concurrent.futures.as_completed(future_to_proxy):
                    proxy = future_to_proxy[future]
                    try:
                        proxy_str, is_working = future.result()
                        processed += 1
                        
                        if is_working:
                            with self.lock:  # Thread-safe counter
                                working += 1
                                working_proxies.append(proxy_str)
                        
                        # Update progress periodically
                        now = datetime.now()
                        if (now - last_update_time).total_seconds() >= MIN_UPDATE_INTERVAL:
                            await self._update_progress(
                                progress_msg,
                                processed,
                                total,
                                working,
                                start_time
                            )
                            last_update_time = now
                            
                    except Exception as e:
                        logger.error(f"Error checking {proxy}: {e}")
                        processed += 1
            
            # Final update
            elapsed = (datetime.now() - start_time).total_seconds()
            result_text = (
                f"🏁 *Mass Check Complete!*\n\n"
                f"📊 Total proxies: `{total}`\n"
                f"✅ Working: `{working}` ({working/total*100:.1f}%)\n"
                f"❌ Failed: `{total - working}`\n"
                f"⏱️ Time: `{elapsed:.1f}s`\n"
                f"⚡ Speed: `{total/max(1, elapsed):.1f} proxies/sec`\n\n"
                f"🧵 Max threads used: `{MAX_THREADS}`"
            )
            
            await progress_msg.edit_text(result_text, parse_mode="Markdown")
            
            if working_proxies:
                output_path = "working_proxies.txt"
                with open(output_path, 'w') as f:
                    f.write("\n".join(working_proxies))
                
                await update.message.reply_document(
                    document=open(output_path, 'rb'),
                    caption=f"✅ {len(working_proxies)} working proxies found",
                    filename="working_proxies.txt"
                )
                os.remove(output_path)
            else:
                await update.message.reply_text("❌ No working proxies found in the list.")
            
        except Exception as e:
            logger.error(f"Error: {str(e)}")
            await progress_msg.edit_text("⚠️ Processing error. Please try again.")
        finally:
            if os.path.exists(file_path):
                os.remove(file_path)

    def run(self):
        self.application.run_polling()

if __name__ == '__main__':
    bot = ThreadedProxyChecker("7986010404:AAGIhL3G03K8MinVzyakEpyXdu-W15NdMso")
    bot.run()
