"""La ventana de LinVideo (GTK 4 + libadwaita). El núcleo no depende de nada de aquí."""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gst", "1.0")
