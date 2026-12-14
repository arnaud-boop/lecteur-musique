"""Le lecteur a-t-il Internet ? On essaie de joindre Spotify."""
import socket


def internet_disponible(delai=3.0):
    try:
        with socket.create_connection(("api.spotify.com", 443), timeout=delai):
            return True
    except OSError:
        return False
