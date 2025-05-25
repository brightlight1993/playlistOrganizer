from PIL import Image

# Lade die PNG-Datei
img = Image.open("icon.png")

# Optional: Größe auf Standard-Icongrößen bringen
sizes = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]

# Speichern als ICO mit mehreren Größen
img.save("icon.ico", format="ICO", sizes=sizes)

print("✅ Icon gespeichert als dein_icon.ico")
