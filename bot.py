import os
import logging
import asyncio
import img2pdf
from PIL import Image, ImageDraw, ImageFont
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from telegram import Update
from telegram.ext import (
    Application, CommandHandler, ContextTypes, MessageHandler, 
    filters, ConversationHandler
)

# --- Setup Logging ---
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# --- Configuration ---
TOKEN = os.environ.get("BOT_TOKEN")
if not TOKEN:
    raise ValueError("BOT_TOKEN environment variable is not set!")

RENDER_URL = os.environ.get("RENDER_EXTERNAL_URL")
PORT = int(os.environ.get("PORT", 8000))

# --- Conversation States ---
TEXT_WAITING = 1  # Waiting for user to send text for image generation

# --- Store data for each user ---
user_sessions = {}      # For image→PDF: stores list of image paths
text_sessions = {}      # For text→image: stores temporary state

# --- Helper Function: Text to Image ---
def create_text_image(text: str, output_path: str, width: int = 800, height: int = 600):
    """Creates an image with the given text centered on a gradient background."""
    # Create a gradient background
    image = Image.new('RGB', (width, height), color=(41, 128, 185))  # Nice blue
    draw = ImageDraw.Draw(image)
    
    # Try to load a font, fall back to default if not available
    try:
        # For Render deployment, we'll use the default PIL font
        font = ImageFont.load_default()
        # You can also download a custom font file and include it in your repo
    except:
        font = ImageFont.load_default()
    
    # Word wrap function
    def wrap_text(text, font, max_width):
        lines = []
        words = text.split()
        current_line = []
        
        for word in words:
            test_line = ' '.join(current_line + [word])
            bbox = draw.textbbox((0, 0), test_line, font=font)
            if bbox[2] - bbox[0] <= max_width:
                current_line.append(word)
            else:
                if current_line:
                    lines.append(' '.join(current_line))
                current_line = [word]
        
        if current_line:
            lines.append(' '.join(current_line))
        return lines
    
    # Wrap and center text
    max_width = width - 100
    lines = wrap_text(text, font, max_width)
    
    # Calculate total height
    line_height = 20
    total_height = len(lines) * line_height
    y_start = (height - total_height) // 2
    
    # Draw each line
    for i, line in enumerate(lines):
        bbox = draw.textbbox((0, 0), line, font=font)
        text_width = bbox[2] - bbox[0]
        x = (width - text_width) // 2
        y = y_start + i * line_height
        draw.text((x, y), line, fill=(255, 255, 255), font=font)
    
    # Add a subtle border
    draw.rectangle([0, 0, width-1, height-1], outline=(255, 255, 255), width=3)
    
    image.save(output_path)
    return output_path

# --- Bot Handlers ---

# ===== IMAGE TO PDF COMMANDS =====
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 Hello! I can:\n"
        "📸 Convert images to PDF: Send me images then use /done\n"
        "📝 Convert text to image: Use /text2image\n"
        "Use /cancel to abort any operation."
    )

async def handle_image(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in user_sessions:
        user_sessions[user_id] = []

    photo_file = await update.message.photo[-1].get_file()
    file_path = f"temp_{user_id}_{update.message.message_id}.jpg"
    await photo_file.download_to_drive(file_path)
    user_sessions[user_id].append(file_path)
    
    await update.message.reply_text(
        f"✅ Image added. You have {len(user_sessions[user_id])} image(s). Send more or /done."
    )

async def done(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    image_paths = user_sessions.get(user_id, [])
    
    if not image_paths:
        await update.message.reply_text("⚠️ No images to convert. Send me some images first!")
        return

    await update.message.reply_text("🔄 Generating your PDF...")
    pdf_path = f"output_{user_id}.pdf"
    
    try:
        with open(pdf_path, "wb") as f:
            f.write(img2pdf.convert(image_paths))
        
        with open(pdf_path, 'rb') as pdf_file:
            await update.message.reply_document(
                document=pdf_file,
                filename=f"converted_images_{user_id}.pdf",
                caption=f"✅ Here's your PDF with {len(image_paths)} page(s)!"
            )
        
        # Cleanup
        for path in image_paths:
            if os.path.exists(path):
                os.remove(path)
        if os.path.exists(pdf_path):
            os.remove(pdf_path)
            
    except Exception as e:
        logger.error(f"PDF generation error: {e}")
        await update.message.reply_text(f"❌ Error generating PDF: {str(e)}")
    
    user_sessions[user_id] = []

# ===== TEXT TO IMAGE COMMANDS =====
async def text2image_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    text_sessions[user_id] = True
    await update.message.reply_text(
        "📝 Please send me the text you want to convert to an image.\n"
        "Maximum recommended length: 200 characters.\n"
        "Use /cancel to abort."
    )
    return TEXT_WAITING

async def receive_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    text = update.message.text
    
    if len(text) > 500:
        await update.message.reply_text(
            "⚠️ Text is too long (max 500 characters). Please send a shorter text."
        )
        return TEXT_WAITING
    
    await update.message.reply_text("🎨 Creating your image...")
    image_path = f"text_image_{user_id}.png"
    
    try:
        create_text_image(text, image_path)
        
        with open(image_path, 'rb') as img_file:
            await update.message.reply_photo(
                photo=img_file,
                caption=f"✅ Here's your image with text:\n\"{text[:50]}{'...' if len(text)>50 else ''}\""
            )
        
        if os.path.exists(image_path):
            os.remove(image_path)
            
    except Exception as e:
        logger.error(f"Text-to-image error: {e}")
        await update.message.reply_text(f"❌ Error creating image: {str(e)}")
    
    # Clear session
    if user_id in text_sessions:
        del text_sessions[user_id]
    return ConversationHandler.END

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    
    # Clean up image sessions
    if user_id in user_sessions:
        for path in user_sessions[user_id]:
            if os.path.exists(path):
                os.remove(path)
        user_sessions[user_id] = []
    
    # Clean up text sessions
    if user_id in text_sessions:
        del text_sessions[user_id]
    
    await update.message.reply_text("❌ Operation cancelled.")
    return ConversationHandler.END

# --- Webhook and Server Setup ---
async def main():
    # Create Telegram Bot Application
    app = Application.builder().token(TOKEN).updater(None).build()
    
    # Add handlers
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("done", done))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(MessageHandler(filters.PHOTO, handle_image))
    
    # Text-to-image conversation handler
    text_conv_handler = ConversationHandler(
        entry_points=[CommandHandler("text2image", text2image_start)],
        states={
            TEXT_WAITING: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_text),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )
    app.add_handler(text_conv_handler)
    
    # Set webhook
    if RENDER_URL:
        webhook_path = "/telegram"
        await app.bot.set_webhook(url=f"{RENDER_URL}{webhook_path}")
        logger.info(f"✅ Webhook set to {RENDER_URL}{webhook_path}")
    else:
        logger.warning("⚠️ RENDER_EXTERNAL_URL not set.")

    # Create Starlette web server
    async def telegram_webhook(request: Request):
        try:
            data = await request.json()
            update = Update.de_json(data, app.bot)
            await app.update_queue.put(update)
            return Response(status_code=200)
        except Exception as e:
            logger.error(f"Error processing update: {e}")
            return Response(status_code=500)

    async def health_check(_: Request):
        return PlainTextResponse("OK")

    starlette_app = Starlette(routes=[
        Route("/telegram", telegram_webhook, methods=["POST"]),
        Route("/healthcheck", health_check, methods=["GET"]),
    ])

    # Run server
    logger.info(f"🚀 Starting web server on port {PORT}...")
    import uvicorn
    webserver = uvicorn.Server(
        uvicorn.Config(starlette_app, host="0.0.0.0", port=PORT, log_level="info")
    )
    
    async with app:
        await app.start()
        await webserver.serve()
        await app.stop()

if __name__ == "__main__":
    asyncio.run(main())
