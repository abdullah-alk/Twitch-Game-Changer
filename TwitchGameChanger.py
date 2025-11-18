import os
import json
import winreg
import subprocess
from pathlib import Path
from typing import List, Set
import tkinter as tk
from tkinter import ttk, messagebox
import threading
import socket
import time
import sys
import gc
import base64
import hashlib

# Try to import PIL for rounded corners
try:
    from PIL import Image, ImageDraw, ImageTk
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

# App version and update settings
APP_VERSION = "1.0.6"  # Update this when releasing new versions
GITHUB_REPO = "abdullah-alk/Twitch-Game-Changer"  # Change to your actual GitHub repo
GITHUB_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
UPDATE_CHECK_FILE = None  # Will be set after APP_DATA_DIR is created

# Optional modules (lazy/light usage)
try:
    import pystray
    from pystray import MenuItem as item
    TRAY_AVAILABLE = True
except Exception:
    pystray = None
    item = None
    TRAY_AVAILABLE = False

# Detect startup mode
STARTUP_MODE = "--startup" in sys.argv

# App directories & files
APP_DATA_DIR = Path(os.getenv('APPDATA', os.path.expanduser('~'))) / "TwitchGameChanger"
APP_DATA_DIR.mkdir(exist_ok=True)
TWITCH_CONFIG_FILE = APP_DATA_DIR / 'twitch_config.json'
EXCLUDED_GAMES_FILE = APP_DATA_DIR / 'excluded_games.json'
GAMES_CACHE_FILE = APP_DATA_DIR / 'games_cache.json'
UPDATE_CHECK_FILE = APP_DATA_DIR / 'last_update_check.json'

# Token Encryption
class TokenEncryption:
    """Secure token storage with machine-specific encryption"""
    @staticmethod
    def _get_machine_key():
        try:
            import uuid, platform
            machine_id = str(uuid.getnode()) + platform.node()
            return hashlib.sha256(machine_id.encode()).digest()
        except: 
            return hashlib.sha256(b'default_key_fallback').digest()
    
    @staticmethod
    def encrypt(data: str) -> str:
        if not data: return ""
        try:
            from cryptography.fernet import Fernet
            key = base64.urlsafe_b64encode(TokenEncryption._get_machine_key())
            return Fernet(key).encrypt(data.encode()).decode()
        except:
            # Fallback XOR encryption
            key = TokenEncryption._get_machine_key()
            encrypted = bytearray()
            for i, char in enumerate(data.encode()):
                encrypted.append(char ^ key[i % len(key)])
            return base64.b64encode(encrypted).decode()
    
    @staticmethod
    def decrypt(data: str) -> str:
        if not data: return ""
        try:
            from cryptography.fernet import Fernet
            key = base64.urlsafe_b64encode(TokenEncryption._get_machine_key())
            return Fernet(key).decrypt(data.encode()).decode()
        except:
            try:
                # Fallback XOR decryption
                key = TokenEncryption._get_machine_key()
                encrypted = base64.b64decode(data.encode())
                decrypted = bytearray()
                for i, byte in enumerate(encrypted):
                    decrypted.append(byte ^ key[i % len(key)])
                return decrypted.decode()
            except:
                # Backward compatibility - return plaintext if decryption fails
                return data

# ---------- Rounded Corner Helper ----------
def create_rounded_rectangle(width, height, radius, fill_color):
    """Create a rounded rectangle image using PIL"""
    if not PIL_AVAILABLE:
        return None
    
    # Create image with transparency
    image = Image.new('RGBA', (width, height), (0, 0, 0, 0)) # type: ignore
    draw = ImageDraw.Draw(image) # type: ignore
    
    # Convert hex color to RGB
    if fill_color.startswith('#'):
        fill_color = fill_color.lstrip('#')
        rgb = tuple(int(fill_color[i:i+2], 16) for i in (0, 2, 4))
    else:
        rgb = (26, 31, 58)  # Default color
    
    # Draw rounded rectangle
    draw.rounded_rectangle(
        [(0, 0), (width-1, height-1)],
        radius=radius,
        fill=rgb + (255,)
    )
    
    return ImageTk.PhotoImage(image) # type: ignore

class RoundedFrame(tk.Canvas):
    """A frame with rounded corners"""
    def __init__(self, parent, width, height, corner_radius, bg_color, **kwargs):
        tk.Canvas.__init__(self, parent, width=width, height=height, 
                          bg=parent['bg'], highlightthickness=0, **kwargs)
        self.corner_radius = corner_radius
        self.bg_color = bg_color
        
        if PIL_AVAILABLE:
            self._draw_rounded_rect()
        else:
            # Fallback: just use regular rectangle
            self.create_rectangle(0, 0, width, height, fill=bg_color, outline=bg_color)
    
    def _draw_rounded_rect(self):
        """Draw a rounded rectangle on the canvas"""
        width = self.winfo_reqwidth()
        height = self.winfo_reqheight()
        radius = self.corner_radius
        
        # Convert hex to RGB
        if self.bg_color.startswith('#'):
            hex_color = self.bg_color.lstrip('#')
            r, g, b = tuple(int(hex_color[i:i+2], 16) for i in (0, 2, 4))
            rgb_color = f'#{r:02x}{g:02x}{b:02x}'
        else:
            rgb_color = self.bg_color
        
        # Create polygon points for rounded rectangle
        points = [
            radius, 0,
            width - radius, 0,
            width, 0,
            width, radius,
            width, height - radius,
            width, height,
            width - radius, height,
            radius, height,
            0, height,
            0, height - radius,
            0, radius,
            0, 0,
            radius, 0
        ]
        
        # Draw the rounded rectangle
        self.create_polygon(points, fill=rgb_color, smooth=True, outline=rgb_color)

# ---------- Auto Updater ----------
class AutoUpdater:
    """Handles automatic updates from GitHub releases"""
    
    def __init__(self, current_version: str, repo: str, api_url: str):
        self.current_version = current_version
        self.repo = repo
        self.api_url = api_url
        self.last_check_file = UPDATE_CHECK_FILE
    
    @staticmethod
    def parse_version(version_str: str) -> tuple:
        """Parse version string like '1.0.0' or 'v1.0.0' into tuple (1, 0, 0)"""
        try:
            # Remove 'v' prefix if present
            version_str = version_str.lstrip('v')
            # Handle versions like "1.0" or "1.0.0"
            parts = version_str.split('.')
            while len(parts) < 3:
                parts.append('0')
            return tuple(map(int, parts[:3]))
        except:
            return (0, 0, 0)
    
    def should_check_for_updates(self) -> bool:
        """Check if enough time has passed since last update check (24 hours)"""
        try:
            if not self.last_check_file.exists(): # type: ignore
                return True
            
            with open(self.last_check_file, 'r') as f: # type: ignore
                data = json.load(f)
                last_check = data.get('last_check', 0)
                # Check every 24 hours
                return (time.time() - last_check) > 86400
        except:
            return True
    
    def save_last_check(self):
        """Save the timestamp of the last update check"""
        try:
            with open(self.last_check_file, 'w') as f: # type: ignore
                json.dump({'last_check': time.time()}, f)
        except:
            pass
    
    def check_for_updates(self) -> dict:
        """
        Check GitHub for new releases
        Returns: dict with 'available', 'version', 'download_url', 'release_notes'
        """
        try:
            import requests
            response = requests.get(self.api_url, timeout=10)
            
            if response.status_code != 200:
                return {'available': False, 'error': 'Failed to check for updates'}
            
            release_data = response.json()
            latest_version = release_data.get('tag_name', '').lstrip('v')
            
            # Compare versions
            current = self.parse_version(self.current_version)
            latest = self.parse_version(latest_version)
            
            if latest > current:
                # Find the installer .exe asset
                download_url = None
                file_size = 0
                for asset in release_data.get('assets', []):
                    name_lower = asset['name'].lower()
                    # Look for the installer exe (TwitchGameChangerInstaller.exe or similar)
                    if 'installer' in name_lower and name_lower.endswith('.exe'):
                        download_url = asset['browser_download_url']
                        file_size = asset.get('size', 0)
                        break
                
                if not download_url:
                    # Fallback: look for any .exe
                    for asset in release_data.get('assets', []):
                        if asset['name'].endswith('.exe'):
                            download_url = asset['browser_download_url']
                            file_size = asset.get('size', 0)
                            break
                
                return {
                    'available': True,
                    'version': latest_version,
                    'download_url': download_url,
                    'file_size': file_size,
                    'release_notes': release_data.get('body', 'No release notes available.'),
                    'html_url': release_data.get('html_url', '')
                }
            
            return {'available': False}
        
        except Exception as e:
            return {'available': False, 'error': str(e)}
    
    def download_and_install_update(self, download_url: str, callback=None) -> bool:
        """
        Download the installer and run it
        Returns: True if successful, False otherwise
        """
        try:
            import requests
            
            if callback:
                callback("Downloading installer...")
            
            # Download the installer
            response = requests.get(download_url, stream=True, timeout=60)
            
            if response.status_code != 200:
                if callback:
                    callback("Failed to download installer")
                return False
            
            # Save installer to temp location
            installer_path = APP_DATA_DIR / "TwitchGameChangerInstaller_Update.exe"
            
            # Download with progress
            total_size = int(response.headers.get('content-length', 0))
            downloaded = 0
            
            with open(installer_path, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        if callback and total_size > 0:
                            progress = int((downloaded / total_size) * 100)
                            callback(f"Downloading... {progress}%")
            
            if callback:
                callback("Starting installer...")
            
            # Run the installer silently with /SILENT flag (Inno Setup)
            # /CLOSEAPPLICATIONS will close the current instance
            # /RESTARTAPPLICATIONS will restart after install
            subprocess.Popen([
                str(installer_path),
                '/SILENT',
                '/CLOSEAPPLICATIONS',
                '/RESTARTAPPLICATIONS'
            ])
            
            # Give installer a moment to start
            time.sleep(1)
            
            return True
            
        except Exception as e:
            if callback:
                callback(f"Update failed: {str(e)}")
            return False
    
    def download_installer_for_manual_install(self, download_url: str, callback=None) -> str:
        """
        Download installer for manual installation
        Returns: Path to downloaded installer or None
        """
        try:
            import requests
            
            if callback:
                callback("Downloading installer...")
            
            response = requests.get(download_url, stream=True, timeout=60)
            
            if response.status_code != 200:
                return None # type: ignore
            
            installer_path = APP_DATA_DIR / "TwitchGameChangerInstaller_Update.exe"
            
            total_size = int(response.headers.get('content-length', 0))
            downloaded = 0
            
            with open(installer_path, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        if callback and total_size > 0:
                            progress = int((downloaded / total_size) * 100)
                            callback(f"Downloading... {progress}%")
            
            if callback:
                callback("Download complete!")
            
            return str(installer_path)
            
        except Exception:
            return None # type: ignore

# Data Models
class Game:
    __slots__ = ['name', 'path', 'platform', 'exe_path', 'alt_paths']  # Reduce memory usage per game object
    
    def __init__(self, name: str, path: str, platform: str, exe_path: str = "", alt_paths: List[str] = None): # type: ignore
        self.name = name
        self.path = path
        self.platform = platform
        self.exe_path = exe_path if exe_path else path
        self.alt_paths = alt_paths if alt_paths else []  # Store alternate installation paths for multi-platform games



# Twitch Integration
class TwitchBot:
    CLIENT_ID = 'bx6wngghort5hzinkao14iokr4gj43'  # kept as in file
    _authenticating = False  # Class-level flag to prevent multiple auth dialogs

    def __init__(self):
        self.config = self.load_config()
        # Decrypt tokens on load
        encrypted_access_token = self.config.get('access_token')
        encrypted_refresh_token = self.config.get('refresh_token')
        self.access_token = TokenEncryption.decrypt(encrypted_access_token) if encrypted_access_token else None
        self.refresh_token = TokenEncryption.decrypt(encrypted_refresh_token) if encrypted_refresh_token else None
        self.user_id = self.config.get('user_id', None)
        self.token_timestamp = self.config.get('token_timestamp', 0)

    def load_config(self) -> dict:
        try:
            if TWITCH_CONFIG_FILE.exists():
                with open(TWITCH_CONFIG_FILE, 'r') as f:
                    cfg = json.load(f)
                    return cfg
        except Exception:
            pass
        return {'channel_name': '', 'enabled': False, 'access_token': None, 'user_id': None, 'last_token_refresh': 0}

    def save_config(self):
        try:
            import time
            # Encrypt tokens before saving
            config_to_save = self.config.copy()
            if self.access_token:
                config_to_save['access_token'] = TokenEncryption.encrypt(self.access_token)
            if self.refresh_token:
                config_to_save['refresh_token'] = TokenEncryption.encrypt(self.refresh_token)
            
            # Ensure token_timestamp is saved (critical for age calculation!)
            if hasattr(self, 'token_timestamp'):
                config_to_save['token_timestamp'] = self.token_timestamp
            
            # Save last refresh timestamp
            if 'last_token_refresh' not in config_to_save:
                config_to_save['last_token_refresh'] = time.time()
            
            with open(TWITCH_CONFIG_FILE, 'w') as f:
                json.dump(config_to_save, f, indent=2)
        except Exception:
            pass

    def update_config(self, channel: str, enabled: bool):
        self.config['channel_name'] = channel
        self.config['enabled'] = enabled
        if self.access_token:
            self.config['access_token'] = self.access_token  # Will be encrypted in save_config
        if self.user_id:
            self.config['user_id'] = self.user_id
        self.save_config()
    
    def is_authenticated(self) -> bool:
        """Check if user is authenticated with valid token and enabled"""
        return (self.access_token is not None and 
                self.config.get('enabled', False) and 
                self.config.get('channel_name', '') != '')

    def authenticate(self, silent: bool = False) -> bool:
        """Device flow with refresh token storage for perpetual authentication. 
        Only one auth dialog at a time.
        
        Args:
            silent: If True, fail silently without showing UI (for automatic re-auth attempts)
        """
        # Prevent multiple authentication dialogs
        if TwitchBot._authenticating:
            return False
        
        # NOTE: We removed the channel_name check here because:
        # 1. Channel name is fetched automatically after authentication
        # 2. This was blocking initial authentication attempts
        # The channel_name will be populated by get_user_id() after successful auth
        
        # If silent mode and we already have a refresh token, don't show dialog
        # This means tokens expired and we should just wait for manual re-auth
        if silent and self.refresh_token is not None:
            return False
        
        try:
            TwitchBot._authenticating = True
            import requests, webbrowser, time, threading
            r = requests.post('https://id.twitch.tv/oauth2/device',
                              data={'client_id': self.CLIENT_ID,
                                    'scopes': 'channel:manage:broadcast'},
                              timeout=10)
            if r.status_code != 200:
                TwitchBot._authenticating = False
                return False

            data = r.json()
            user_code, device_code = data['user_code'], data['device_code']
            verify_url = data.get('verification_uri', 'https://www.twitch.tv/activate')
            expires_in = data.get('expires_in', 1800)
            interval = data.get('interval', 5)

            # Only open browser and show popup if not in silent mode
            if not silent:
                webbrowser.open(verify_url)

                popup = tk.Toplevel()
                popup.title("Twitch Authentication")
                popup.geometry("450x320")
                popup.configure(bg="#0f1629")

                tk.Label(popup, text="🔐 Twitch Authentication",
                         font=("Segoe UI", 16, "bold"), bg="#0f1629", fg="#ffffff").pack(pady=15)
                tk.Label(popup, text="Enter this code on Twitch:",
                         bg="#0f1629", fg="#9ca3af", font=("Segoe UI", 11)).pack()
                tk.Label(popup, text=user_code,
                         bg="#0f1629", fg="#9146ff", font=("Segoe UI", 34, "bold")).pack(pady=10)
                tk.Label(popup, text="Waiting for you to authorize...",
                         bg="#0f1629", fg="#60a5fa").pack(pady=10)
                
                # Perpetual auth message
                info_frame = tk.Frame(popup, bg="#1a1f3a")
                info_frame.pack(pady=15, padx=30, fill="x")
                tk.Label(info_frame, text="✨ This is a one-time setup!", font=("Segoe UI", 10, "bold"), bg="#1a1f3a", fg="#10b981").pack(pady=6)
                tk.Label(info_frame, text="After authentication, your tokens will\nauto-refresh every 2-3 hours forever!", font=("Segoe UI", 9), bg="#1a1f3a", fg="#9ca3af", justify="center").pack(pady=(0, 6))

            token_data = {}

            def poll():
                start = time.time()
                while time.time() - start < expires_in:
                    time.sleep(interval)
                    t = requests.post('https://id.twitch.tv/oauth2/token', data={
                        'client_id': self.CLIENT_ID,
                        'device_code': device_code,
                        'grant_type': 'urn:ietf:params:oauth:grant-type:device_code'
                    }, timeout=10)
                    if t.status_code == 200:
                        token_data.update(t.json())
                        if not silent:
                            popup.after(0, popup.destroy) # type: ignore
                        break

            threading.Thread(target=poll, daemon=True).start()
            
            if not silent:
                popup.wait_window() # type: ignore
            else:
                # In silent mode, just wait for the polling to complete
                time.sleep(2)  # Give it a moment, but don't block forever

            if 'access_token' in token_data:
                self.access_token = token_data['access_token']
                self.refresh_token = token_data.get('refresh_token')
                self.token_timestamp = time.time()
                
                
                
                self.config.update({
                    'access_token': self.access_token,
                    'refresh_token': self.refresh_token,
                    'token_timestamp': self.token_timestamp
                })
                self.save_config()
                TwitchBot._authenticating = False
                return True
            
            TwitchBot._authenticating = False
            return False
        except Exception:
            TwitchBot._authenticating = False
            return False

    def refresh_access_token(self) -> bool: # type: ignore
        """Use stored refresh_token to get a new access_token silently.
        For Twitch device code flow, refresh tokens work indefinitely if used regularly.
        
        IMPORTANT: Device flow does NOT need client_secret to refresh!"""
        if not self.refresh_token:
            return False
        
        try:
            import requests
            import time
            
            # For device code flow, only send client_id and refresh_token
            # Do NOT send client_secret (we don't have one and don't need one!)
            r = requests.post('https://id.twitch.tv/oauth2/token', data={
                'grant_type': 'refresh_token',
                'refresh_token': self.refresh_token,
                'client_id': self.CLIENT_ID
            }, timeout=10)
            
            
            if r.status_code == 200:
                d = r.json()
                old_timestamp = self.token_timestamp
                
                self.access_token = d.get('access_token')
                self.token_timestamp = time.time()
                self.config['access_token'] = self.access_token
                self.config['token_timestamp'] = self.token_timestamp
                self.config['last_token_refresh'] = time.time()
                
                # IMPORTANT: Twitch may return a new refresh token - update it!
                if 'refresh_token' in d:
                    self.refresh_token = d['refresh_token']
                    self.config['refresh_token'] = self.refresh_token
                
                self.save_config()
                
                # Show timestamp reset
                return True
                
            elif r.status_code == 400:
                # Parse error details
                try:
                    error_data = r.json()
                    error_msg = error_data.get('message', '')
                    error_status = error_data.get('status', '')
                    
                    # Check if it's an invalid refresh token
                    if 'invalid' in error_msg.lower() or 'token' in error_msg.lower():
                        # Only clear the refresh token if it's truly invalid
                        self.refresh_token = None
                        self.config['refresh_token'] = None
                        self.save_config()
                        return False
                    else:
                        # Some other 400 error - don't destroy the token yet
                        
                        return False
                except:
                    return False
                    
            elif r.status_code == 401:
                # Clear invalid refresh token
                self.refresh_token = None
                self.config['refresh_token'] = None
                self.save_config()
                return False
                
                
        except Exception as e:
            import traceback
            traceback.print_exc()
            return False

    def ensure_token_valid(self) -> bool:
        """Check if token is valid and refresh if needed.
        
        Device flow tokens from Twitch:
        - Access tokens last ~4 hours
        - Refresh tokens work FOREVER if used regularly
        - We refresh at 3 hours to stay safe
        
        Returns True if token is valid, False if user needs to re-authenticate"""
        import time
        
        # If no access token at all, can't validate
        if not self.access_token:
            return False
        
        # Calculate token age
        token_age = time.time() - self.token_timestamp if self.token_timestamp else float('inf')
        hours = token_age / 3600
        THREE_HOURS = 3 * 60 * 60  # 3 hours in seconds
        
        
        # Proactively refresh at 3 hours (before 4-hour expiration)
        if token_age >= THREE_HOURS:
            
            if self.refresh_token:
                if self.refresh_access_token():
                    return True
                
                    # Fall through to validation
                # Fall through to validation
        
        try:
            import requests
            headers = {
                'Authorization': f'Bearer {self.access_token}',
                'Client-Id': self.CLIENT_ID
            }
            r = requests.get('https://api.twitch.tv/helix/users', headers=headers, timeout=6)
            
            
            if r.status_code == 200:
                # Token is valid!
                return True
                
            elif r.status_code == 401:
                # Token expired or invalid
                
                # Try emergency refresh if we have a refresh token
                if self.refresh_token:
                    if self.refresh_access_token():
                        return True
                
                # Can't recover - clear everything
                self.access_token = None
                self.refresh_token = None
                self.config['access_token'] = None
                self.config['refresh_token'] = None
                self.save_config()
                return False
                
            else:
                # Unexpected error - be optimistic
                return True
                
        except Exception as e:
            # Network error - assume token is okay
            return True

    def get_user_id(self) -> bool:
        if not self.access_token:
            return False
        try:
            import requests
            headers = {'Authorization': f'Bearer {self.access_token}'}
            # try /userinfo first
            try:
                resp = requests.get('https://id.twitch.tv/oauth2/userinfo', headers=headers, timeout=10)
                if resp.status_code == 200:
                    data = resp.json()
                    self.user_id = data.get('sub')
                    self.config['channel_name'] = data.get('preferred_username', self.config.get('channel_name', ''))
                    self.save_config()
                    return True
            except Exception:
                pass

            headers = {'Authorization': f'Bearer {self.access_token}', 'Client-Id': self.CLIENT_ID}
            resp = requests.get('https://api.twitch.tv/helix/users', headers=headers, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                if data.get('data'):
                    user = data['data'][0]
                    self.user_id = user.get('id')
                    self.config['channel_name'] = user.get('login', self.config.get('channel_name', ''))
                    self.save_config()
                    return True
            return False
        except Exception:
            return False

    # Game name mapping for games that have different names on Twitch
    GAME_NAME_MAPPING = {
        'little nightmares enhanced edition': 'Little Nightmares II Enhanced Edition',
        'little nightmares': 'Little Nightmares II Enhanced Edition',
        # Add more mappings here as needed
    }

    def smart_search_game(self, game_name: str, is_game_running=True):
        """
        Smart Twitch category picker:
        - Exact match first
        - If not found, take top result
        - If no results but a game is running, set to 'Games + Demos'
        - If nothing running, set to 'Just Chatting'
        """
        if not game_name:
            # No active game detected → Just Chatting
            return "509658"

        # Apply game name mapping if exists
        game_name_lower = game_name.strip().lower()
        mapped_name = self.GAME_NAME_MAPPING.get(game_name_lower, game_name)

        try:
            import requests
            headers = {
                'Authorization': f'Bearer {self.access_token}',
                'Client-Id': self.CLIENT_ID
            }

            # Search Twitch categories
            r = requests.get(
                'https://api.twitch.tv/helix/search/categories',
                params={'query': mapped_name},
                headers=headers,
                timeout=6
            )

            if r.status_code == 200:
                results = r.json().get('data', [])
                if results:
                    lower_query = mapped_name.strip().lower()

                    # 1️⃣ Exact match (case-insensitive)
                    for item in results:
                        if item.get('name', '').strip().lower() == lower_query:
                            return item['id']

                    # 2️⃣ Top result fallback
                    return results[0]['id']

            # 3️⃣ If no result but a game is running → Games + Demos
            if is_game_running:
                # Games + Demos category ID (verified from Twitch)
                return "66082"

            # 4️⃣ No game → Just Chatting
            return "509658"

        except Exception:
            # Network or token error → fallback depending on context
            return "66082" if is_game_running else "509658"





    def change_category(self, game_name: str) -> bool:
        if not self.config.get('enabled'):
            return False
        
        # Ensure token is valid (will refresh if > 2.5 hours old)
        if not self.ensure_token_valid():
            return False

        if not self.user_id and not self.get_user_id():
            return False
        
        # Try API call with automatic retry on token expiration
        max_retries = 2
        for attempt in range(max_retries):
            try:
                import requests
                if game_name.lower() == "just chatting":
                    game_id = "509658"
                else:
                    game_id = self.smart_search_game(game_name, is_game_running=bool(game_name))
                    if not game_id:
                        game_id = "66082" if game_name else "509658"
                
                headers = {'Authorization': f'Bearer {self.access_token}', 
                          'Client-Id': self.CLIENT_ID, 
                          'Content-Type': 'application/json'}
                data = {'game_id': game_id}
                resp = requests.patch(
                    f'https://api.twitch.tv/helix/channels?broadcaster_id={self.user_id}', 
                    headers=headers, 
                    json=data, 
                    timeout=8
                )
                
                # Success!
                if resp.status_code == 204:
                    return True
                
                # Token expired (401) - refresh and retry
                if resp.status_code == 401 and attempt < max_retries - 1:
                    if self.refresh_access_token():
                        continue  # Retry with new token
                    else:
                        return False
                
                # Other error
                return False
                
            except Exception:
                # On error, try refresh on next attempt
                if attempt < max_retries - 1 and self.refresh_token:
                    self.refresh_access_token()
                    continue
                return False
        
        return False

# Game Scanner
class GameScanner:
    # Applications that should NEVER be included in scans
    PERMANENT_EXCLUSIONS = {
        'Steamworks Common Redistributables',
        'Wallpaper Engine',
        'wallpaper engine',
    }
    
    def __init__(self):
        self.excluded = self.load_excluded()

    def load_excluded(self) -> Set[str]:
        try:
            if EXCLUDED_GAMES_FILE.exists():
                with open(EXCLUDED_GAMES_FILE, 'r') as f:
                    return set(json.load(f).get('excluded', []))
        except Exception:
            pass
        return set()

    def save_excluded(self):
        try:
            with open(EXCLUDED_GAMES_FILE, 'w') as f:
                json.dump({'excluded': list(self.excluded)}, f, indent=2)
        except Exception:
            pass

    def exclude(self, name: str):
        self.excluded.add(name)
        self.save_excluded()

    def unexclude(self, name: str):
        if name in self.excluded:
            self.excluded.remove(name)
            self.save_excluded()
            return True
        return False

    def get_excluded_list(self) -> List[str]:
        return sorted(list(self.excluded))

    def is_excluded(self, name: str) -> bool:
        # Check if in permanent exclusions (case-insensitive)
        name_lower = name.lower()
        for perm_exclusion in self.PERMANENT_EXCLUSIONS:
            if name_lower == perm_exclusion.lower():
                return True
        # Check user exclusions
        return name in self.excluded

    def get_drives(self) -> List[str]:
        import string
        return [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]

    def scan_steam(self) -> List[Game]:
        games = []
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam")
            steam_path = Path(winreg.QueryValueEx(key, "SteamPath")[0])
            winreg.CloseKey(key)

            library_file = steam_path / "steamapps" / "libraryfolders.vdf"
            if library_file.exists():
                with open(library_file, 'r', encoding='utf-8') as f:
                    for line in f:
                        if '"path"' in line:
                            path = line.split('"')[3].replace('\\\\', '\\')
                            steamapps = Path(path) / "steamapps"
                            if steamapps.exists():
                                for acf in steamapps.glob("appmanifest_*.acf"):
                                    try:
                                        with open(acf, 'r', encoding='utf-8') as af:
                                            content = af.read()
                                            name = installdir = None
                                            for l in content.split('\n'):
                                                if '"name"' in l:
                                                    name = l.split('"')[3]
                                                if '"installdir"' in l:
                                                    installdir = l.split('"')[3]
                                            if name and installdir and not self.is_excluded(name):
                                                gpath = steamapps / "common" / installdir
                                                if gpath.exists():
                                                    exe_found = None
                                                    
                                                    # Special handling for Marvel Rivals on Steam
                                                    if "marvel rivals" in name.lower():
                                                        # NOTE: Game uses "Marvel" not "MarvelRivals" in exe names!
                                                        marvel_exes = [
                                                            gpath / "Marvel-Win64-Shipping.exe",
                                                            gpath / "Marvel" / "Binaries" / "Win64" / "Marvel-Win64-Shipping.exe",
                                                            gpath / "Binaries" / "Win64" / "Marvel-Win64-Shipping.exe",
                                                            gpath / "MarvelGame" / "Marvel" / "Binaries" / "Win64" / "Marvel-Win64-Shipping.exe",
                                                            # Also check for MarvelRivals variant
                                                            gpath / "MarvelRivals" / "Binaries" / "Win64" / "MarvelRivals-Win64-Shipping.exe",
                                                            gpath / "Binaries" / "Win64" / "MarvelRivals-Win64-Shipping.exe",
                                                            gpath / "MarvelRivals-Win64-Shipping.exe",
                                                        ]
                                                        for marvel_exe in marvel_exes:
                                                            if marvel_exe.exists():
                                                                exe_found = marvel_exe
                                                                break
                                                        
                                                        # If still not found, do a deep search for Marvel Rivals specifically
                                                        if not exe_found:
                                                            try:
                                                                for root, dirs, files in os.walk(gpath):
                                                                    depth = root[len(str(gpath)):].count(os.sep)
                                                                    if depth > 5:
                                                                        dirs.clear()
                                                                        continue
                                                                    for file in files:
                                                                        file_lower = file.lower()
                                                                        # Look for Marvel-Win64-Shipping.exe OR MarvelRivals-Win64-Shipping.exe
                                                                        if (file_lower.endswith('-win64-shipping.exe') and 
                                                                            ('marvel-' in file_lower or 'marvelrivals-' in file_lower)):
                                                                            exe_found = Path(root) / file
                                                                            break
                                                                    if exe_found:
                                                                        break
                                                            except Exception:
                                                                pass
                                                    
                                                    # Standard exe detection if not found yet (for non-Marvel games or as fallback)
                                                    if not exe_found:
                                                        common_exes = [
                                                            gpath / f"{installdir}.exe",
                                                            gpath / f"{name}.exe",
                                                            gpath / "bin" / f"{installdir}.exe",
                                                            gpath / "Binaries" / "Win64" / f"{installdir}.exe",
                                                            gpath / "Binaries" / "Win64" / f"{name}.exe",
                                                            gpath / f"{installdir}-Win64-Shipping.exe",
                                                            gpath / "Game" / f"{installdir}.exe",
                                                            gpath / "Client" / f"{installdir}.exe",
                                                        ]
                                                        for exe_path in common_exes:
                                                            if exe_path.exists():
                                                                exe_found = exe_path
                                                                break
                                                    if not exe_found:
                                                        try:
                                                            skip_patterns = ['unins', 'install', 'setup', 'crash', 'report', 'redist', 'dotnet', 'directx', 'vcredist', 'unity', 'unreal', 'launcher']
                                                            
                                                            # For Marvel Rivals specifically, ONLY accept shipping exe
                                                            if "marvel rivals" in name.lower():
                                                                exes_root = [e for e in gpath.glob("*.exe") 
                                                                            if 'shipping' in e.stem.lower() and not any(skip in e.stem.lower() for skip in skip_patterns)]
                                                            else:
                                                                exes_root = [e for e in gpath.glob("*.exe") 
                                                                            if not any(skip in e.stem.lower() for skip in skip_patterns)]
                                                            
                                                            if exes_root:
                                                                game_exes = [e for e in exes_root if 'game' in e.stem.lower() or installdir.lower() in e.stem.lower()]
                                                                exe_found = game_exes[0] if game_exes else exes_root[0]
                                                            else:
                                                                for root, dirs, files in os.walk(gpath):
                                                                    depth = root[len(str(gpath)):].count(os.sep)
                                                                    if depth > 3:
                                                                        dirs.clear()
                                                                        continue
                                                                    
                                                                    # For Marvel Rivals, ONLY look for shipping exe
                                                                    if "marvel rivals" in name.lower():
                                                                        exe_files = [f for f in files if f.endswith('.exe') 
                                                                                    and 'shipping' in f.lower()
                                                                                    and ('marvel-' in f.lower() or 'marvelrivals-' in f.lower())
                                                                                    and not any(skip in f.lower() for skip in skip_patterns)]
                                                                    else:
                                                                        exe_files = [f for f in files if f.endswith('.exe') 
                                                                                    and not any(skip in f.lower() for skip in skip_patterns)]
                                                                    
                                                                    if exe_files:
                                                                        game_exes = [f for f in exe_files if 'game' in f.lower() or installdir.lower() in f.lower()]
                                                                        exe_found = Path(root) / (game_exes[0] if game_exes else exe_files[0])
                                                                        break
                                                        except Exception:
                                                            pass
                                                    games.append(Game(name, str(gpath), "Steam", str(exe_found) if exe_found else ""))
                                    except Exception:
                                        continue
        except Exception:
            pass
        return games

    def scan_epic(self) -> List[Game]:
        games = []
        manifests = Path(os.environ.get('PROGRAMDATA', 'C:\\ProgramData')) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
        if manifests.exists():
            for manifest in manifests.glob("*.item"):
                try:
                    with open(manifest, 'r') as f:
                        data = json.load(f)
                        name = data.get('DisplayName')
                        location = data.get('InstallLocation')
                        if name and location and Path(location).exists() and not self.is_excluded(name):
                            gpath = Path(location)
                            exe_found = None
                            
                            # Special handling for Marvel Rivals on Epic
                            if "marvel rivals" in name.lower():
                                marvel_exes = [
                                    gpath / "MarvelRivals" / "Binaries" / "Win64" / "MarvelRivals-Win64-Shipping.exe",
                                    gpath / "Binaries" / "Win64" / "MarvelRivals-Win64-Shipping.exe",
                                    gpath / "MarvelRivals-Win64-Shipping.exe",
                                ]
                                for marvel_exe in marvel_exes:
                                    if marvel_exe.exists():
                                        exe_found = marvel_exe
                                        break
                                
                                # If still not found, do a deep search for Marvel Rivals specifically
                                if not exe_found:
                                    try:
                                        for root, dirs, files in os.walk(gpath):
                                            depth = root[len(str(gpath)):].count(os.sep)
                                            if depth > 5:
                                                dirs.clear()
                                                continue
                                            for file in files:
                                                if file.lower() in ['marvelrivals-win64-shipping.exe', 'marvelrivals.exe']:
                                                    exe_found = Path(root) / file
                                                    break
                                            if exe_found:
                                                break
                                    except Exception:
                                        pass
                            
                            # Special handling for Fortnite
                            elif "fortnite" in name.lower():
                                fortnite_exes = [
                                    gpath / "FortniteGame" / "Binaries" / "Win64" / "FortniteClient-Win64-Shipping.exe",
                                    gpath / "Binaries" / "Win64" / "FortniteClient-Win64-Shipping.exe",
                                    gpath / "FortniteClient-Win64-Shipping.exe",
                                ]
                                for fortnite_exe in fortnite_exes:
                                    if fortnite_exe.exists():
                                        exe_found = fortnite_exe
                                        break
                                
                                # If still not found, search for it
                                if not exe_found:
                                    try:
                                        for root, dirs, files in os.walk(gpath):
                                            depth = root[len(str(gpath)):].count(os.sep)
                                            if depth > 5:
                                                dirs.clear()
                                                continue
                                            for file in files:
                                                if file.lower() in ['fortniteclient-win64-shipping.exe', 'fortnite.exe']:
                                                    exe_found = Path(root) / file
                                                    break
                                            if exe_found:
                                                break
                                    except Exception:
                                        pass
                            
                            # Standard detection if not found (for other games or as final fallback)
                            if not exe_found:
                                skip_patterns = ['unins', 'install', 'setup', 'crash']
                                # Don't skip 'launcher' for Marvel Rivals and Fortnite
                                if "marvel rivals" not in name.lower() and "fortnite" not in name.lower():
                                    skip_patterns.append('launcher')
                                
                                for exe in gpath.glob("*.exe"):
                                    if not any(skip in exe.stem.lower() for skip in skip_patterns):
                                        exe_found = exe
                                        break
                            
                            games.append(Game(name, location, "Epic Games", str(exe_found) if exe_found else ""))
                except Exception:
                    continue
        return games

    def scan_gog(self) -> List[Game]:
        games = []
        try:
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\GOG.com\Games")
            i = 0
            while True:
                try:
                    subkey = winreg.OpenKey(key, winreg.EnumKey(key, i))
                    name = winreg.QueryValueEx(subkey, "gameName")[0]
                    path = winreg.QueryValueEx(subkey, "path")[0]
                    exe = winreg.QueryValueEx(subkey, "exe")[0]
                    winreg.CloseKey(subkey)
                    if Path(path).exists() and not self.is_excluded(name):
                        exe_path = str(Path(path) / exe)
                        games.append(Game(name, path, "GOG", exe_path))
                    i += 1
                except OSError:
                    break
            winreg.CloseKey(key)
        except Exception:
            pass
        return games

    def scan_riot(self) -> List[Game]:
        games = []
        for drive in self.get_drives():
            paths = [
                Path(drive) / "Riot Games",
                Path(drive) / "Program Files" / "Riot Games",
                Path(drive) / "ProgramData" / "Riot Games"
            ]
            for riot_path in paths:
                if riot_path.exists():
                    for folder in riot_path.iterdir():
                        if folder.is_dir() and folder.name.lower() not in ['riot client', 'metadata']:
                            exes = list(folder.rglob("*.exe"))
                            if exes and not self.is_excluded(folder.name):
                                if not any(g.name == folder.name for g in games):
                                    exe_found = None
                                    for exe in folder.glob("*.exe"):
                                        if not any(skip in exe.stem.lower() for skip in ['unins', 'install', 'setup']):
                                            exe_found = exe
                                            break
                                    games.append(Game(folder.name, str(folder), "Riot Games", str(exe_found) if exe_found else ""))
        return games

    def scan_battlenet(self) -> List[Game]:
        games = []
        blizz_games = [
            {"name": "Overwatch", "folders": ["Overwatch", "Overwatch 2"], "exe": "Overwatch.exe"},
            {"name": "World of Warcraft", "folders": ["World of Warcraft"], "exe": "Wow.exe"},
            {"name": "Diablo III", "folders": ["Diablo III"], "exe": "Diablo III64.exe"},
            {"name": "Diablo IV", "folders": ["Diablo IV"], "exe": "Diablo IV.exe"},
            {"name": "Hearthstone", "folders": ["Hearthstone"], "exe": "Hearthstone.exe"},
            {"name": "StarCraft II", "folders": ["StarCraft II"], "exe": "SC2_x64.exe"},
            {"name": "Warcraft III", "folders": ["Warcraft III"], "exe": "Warcraft III.exe"},
            {"name": "Heroes of the Storm", "folders": ["Heroes of the Storm"], "exe": "HeroesOfTheStorm_x64.exe"}
        ]
        for drive in self.get_drives():
            drive_path = Path(drive)
            try:
                for item in drive_path.iterdir():
                    if not item.is_dir():
                        continue
                    for game_info in blizz_games:
                        for folder_variant in game_info["folders"]:
                            if item.name.lower() == folder_variant.lower():
                                exe_found = None
                                direct_exe = item / game_info["exe"]
                                if direct_exe.exists() and direct_exe.is_file():
                                    exe_found = direct_exe
                                else:
                                    try:
                                        for root, dirs, files in os.walk(item):
                                            depth = root[len(str(item)):].count(os.sep)
                                            if depth > 3:
                                                dirs.clear()
                                                continue
                                            if game_info["exe"] in files:
                                                exe_found = Path(root) / game_info["exe"]
                                                break
                                    except Exception:
                                        pass
                                if exe_found and not self.is_excluded(game_info["name"]):
                                    if not any(g.name == game_info["name"] for g in games):
                                        games.append(Game(game_info["name"], str(item), "Battle.net", str(exe_found)))
                                        break
            except Exception:
                pass
        return games

    def scan_xbox(self) -> List[Game]:
        games = []
        for drive in self.get_drives():
            search_paths = [
                Path(drive) / "xbox",
                Path(drive) / "Xbox",
                Path(drive) / "Games" / "xbox",
                Path(drive) / "Games" / "Xbox"
            ]
            for xbox_folder in search_paths:
                if not xbox_folder.exists():
                    continue
                for game_folder in xbox_folder.iterdir():
                    if not game_folder.is_dir():
                        continue
                    game_name = game_folder.name
                    content_folder = game_folder / "Content"
                    if not content_folder.exists():
                        content_folder = game_folder / "content"
                    if content_folder.exists():
                        exes = list(content_folder.glob("*.exe"))
                        if exes and not self.is_excluded(game_name):
                            if not any(g.name == game_name for g in games):
                                games.append(Game(game_name, str(content_folder), "Xbox", str(exes[0])))
        return games

    def scan_marvel_rivals_universal(self) -> List[Game]:
        """Scan all drives for Marvel Rivals standalone install (excluding Steam/Epic).
        
        Detects various folder naming conventions:
        - "Marvel Rivals" (with space)
        - "MarvelRivals" (no space)
        - "Marvel_Rivals" (underscore)
        - And nested installations
        """
        games = []
        found_paths = set()
        import string

        drives = [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]

        for drive in drives:
            try:
                for root, dirs, files in os.walk(drive):
                    skip = ['windows', '$recycle.bin', 'system volume information', 'program files', 'program files (x86)']
                    dirs[:] = [d for d in dirs if d.lower() not in skip]

                    if root.count(os.sep) - drive.count(os.sep) > 6:
                        dirs.clear()
                        continue

                    # Look for folder name containing Marvel Rivals (flexible matching)
                    folder_name = os.path.basename(root).lower()
                    
                    # Check for various naming patterns
                    is_marvel_folder = (
                        folder_name == "marvel rivals" or  # "Marvel Rivals" (space)
                        folder_name == "marvelrivals" or   # "MarvelRivals" (no space)
                        folder_name == "marvel_rivals" or  # "Marvel_Rivals" (underscore)
                        folder_name == "marvelsuperwar" or # Alternative name
                        (("marvel" in folder_name and "rival" in folder_name))  # Contains both words
                    )
                    
                    if is_marvel_folder:
                        root_lower = root.lower()
                        
                        # Skip Steam and Epic installations (already handled by other scanners)
                        if "steamapps" in root_lower or "epic" in root_lower:
                            continue

                        game_path = Path(root)
                        exe_found = None

                        # Look specifically for the shipping exe
                        # NOTE: Game uses "Marvel" not "MarvelRivals" in exe names!
                        for r, d2, f2 in os.walk(game_path):
                            for file in f2:
                                file_lower = file.lower()
                                # Look for Marvel-Win64-Shipping.exe OR MarvelRivals-Win64-Shipping.exe
                                if (file_lower.endswith('-win64-shipping.exe') and 
                                    ('marvel-' in file_lower or 'marvelrivals-' in file_lower)):
                                    exe_found = Path(r) / file
                                    break
                            if exe_found:
                                break

                        # Fallback - ONLY accept shipping exe, NOT launcher
                        if not exe_found:
                            for r, d2, f2 in os.walk(game_path):
                                for file in f2:
                                    file_lower = file.lower()
                                    # MUST have "shipping" in the name to be accepted
                                    if (file_lower.endswith(".exe") and 
                                        "shipping" in file_lower and 
                                        ("marvel" in file_lower or "marvelrivals" in file_lower) and
                                        "launcher" not in file_lower):  # Exclude launchers!
                                        exe_found = Path(r) / file
                                        break
                                if exe_found:
                                    break

                        # Detect platform based on path
                        if "netease" in root_lower:
                            platform = "Loading Bay"
                        elif "riot" in root_lower:
                            platform = "Riot Games"  
                        else:
                            platform = "Other"

                        # Only add if we found a valid exe
                        if exe_found:
                            games.append(
                                Game("Marvel Rivals", str(game_path), platform, str(exe_found))
                            )

            except:
                continue

        return games


    def merge_duplicate_games(self, games: List[Game]) -> List[Game]:
        """Merge games with the same name from different platforms into single entries.
        
        This prevents duplicate entries when a game is installed on multiple platforms
        (e.g., Marvel Rivals on Steam + Epic + Loading Bay shows as one entry).
        
        IMPORTANT: Stores ALL installation paths in alt_paths so monitoring works
        for launches from ANY platform!
        """
        game_dict = {}
        
        for game in games:
            # Normalize game name for comparison (case-insensitive, trimmed)
            game_name_normalized = game.name.lower().strip()
            
            if game_name_normalized in game_dict:
                # Game already exists - merge platforms and paths
                existing = game_dict[game_name_normalized]
                
                # Combine platform names if different
                if existing.platform != game.platform:
                    # Parse existing platforms
                    existing_platforms = existing.platform.split(" + ") if " + " in existing.platform else [existing.platform]
                    
                    # Add new platform if not already there
                    if game.platform not in existing_platforms:
                        existing_platforms.append(game.platform)
                    
                    # Sort and combine
                    existing_platforms = sorted(set(existing_platforms))
                    existing.platform = " + ".join(existing_platforms)
                
                # ✅ CRITICAL: Store ALL paths for multi-platform detection
                # This allows monitoring to work when launching from any platform
                if game.path and game.path != existing.path:
                    if game.path not in existing.alt_paths:
                        existing.alt_paths.append(game.path)
                
                # Also store alternate exe paths
                if game.exe_path and game.exe_path != existing.exe_path:
                    if game.exe_path not in existing.alt_paths:
                        existing.alt_paths.append(game.exe_path)
                
            else:
                # First time seeing this game - add it
                game_dict[game_name_normalized] = game
        
        return list(game_dict.values())


    def scan_all(self) -> List[Game]:
        all_games = []
        all_games.extend(self.scan_steam())
        gc.collect()  # Free memory after Steam scan
        all_games.extend(self.scan_epic())
        gc.collect()  # Free memory after Epic scan
        all_games.extend(self.scan_gog())
        gc.collect()  # Free memory after GOG scan
        all_games.extend(self.scan_riot())
        all_games.extend(self.scan_battlenet())
        all_games.extend(self.scan_xbox())
        all_games.extend(self.scan_marvel_rivals_universal())
        gc.collect()  # Final cleanup
        
        # ✅ MERGE DUPLICATE GAMES (same game on multiple platforms)
        all_games = self.merge_duplicate_games(all_games)
        
        return all_games

# Game Monitor
class GameMonitor:
    def __init__(self, games: List[Game], twitch: TwitchBot, status_callback):
        self.games = games
        self.twitch = twitch
        self.status_callback = status_callback
        self.active = False
        self.tracked_pids = {}
        self.exe_map = {}
        self.close_timers = {}

    def build_exe_map(self):
        self.exe_map.clear()
        
        for game in self.games:
            # Special handling for Marvel Rivals - ALWAYS try to find the shipping exe
            if "marvel rivals" in game.name.lower():
                try:
                    # Collect all paths to scan (main path + alternate paths)
                    paths_to_scan = [Path(game.path)]
                    
                    # ✅ CRITICAL: Also scan alternate paths for multi-platform installations
                    if hasattr(game, 'alt_paths') and game.alt_paths:
                        paths_to_scan.extend([Path(p) for p in game.alt_paths if p])
                    
                    
                    # Scan each path (could be Steam, Epic, Loading Bay, etc.)
                    for idx, game_path in enumerate(paths_to_scan):
                        
                        if not game_path.exists():
                            continue
                        
                        exes_found = 0
                        
                        # Common Marvel Rivals executable patterns across platforms
                        # NOTE: The game uses "Marvel" not "MarvelRivals" in exe names!
                        marvel_patterns = [
                            # Steam version - uses "Marvel" not "MarvelRivals"
                            game_path / "Marvel.exe",
                            game_path / "Marvel-Win64-Shipping.exe",
                            game_path / "Marvel" / "Binaries" / "Win64" / "Marvel-Win64-Shipping.exe",
                            game_path / "Binaries" / "Win64" / "Marvel-Win64-Shipping.exe",
                            
                            # Also check for MarvelRivals variant (some versions)
                            game_path / "MarvelRivals.exe",
                            game_path / "MarvelRivals-Win64-Shipping.exe",
                            game_path / "MarvelRivals" / "Binaries" / "Win64" / "MarvelRivals-Win64-Shipping.exe",
                            
                            # Epic Games version
                            game_path / "MarvelRivals-Win64-Shipping.exe",
                            
                            # NetEase/Standalone Launcher version
                            game_path / "Game" / "MarvelRivals" / "Binaries" / "Win64" / "MarvelRivals-Win64-Shipping.exe",
                            game_path / "MarvelGame" / "Marvel" / "Binaries" / "Win64" / "Marvel-Win64-Shipping.exe",
                        ]
                        
                        # Try common patterns first
                        for pattern_path in marvel_patterns:
                            if pattern_path.exists() and pattern_path.is_file():
                                marvel_exe_norm = os.path.normpath(str(pattern_path)).lower()
                                self.exe_map[marvel_exe_norm] = game.name
                                exes_found += 1
                        
                        # Do a thorough recursive search for ONLY the shipping executable
                        # Accept EITHER "Marvel" OR "MarvelRivals" in the filename
                        for root, dirs, files in os.walk(game_path):
                            depth = root[len(str(game_path)):].count(os.sep)
                            if depth > 6:  # Increased depth for nested structures
                                dirs.clear()
                                continue
                            for file in files:
                                file_lower = file.lower()
                                # Add ONLY the actual game executable with "shipping" in name
                                # Accept: Marvel-Win64-Shipping.exe OR MarvelRivals-Win64-Shipping.exe
                                # Reject: Anything with "launcher"
                                if (file_lower.endswith('.exe') and 
                                    'shipping' in file_lower and 
                                    ('marvel-' in file_lower or 'marvelrivals-' in file_lower) and
                                    'launcher' not in file_lower):
                                    marvel_exe = Path(root) / file
                                    marvel_exe_norm = os.path.normpath(str(marvel_exe)).lower()
                                    if marvel_exe_norm not in self.exe_map:
                                        self.exe_map[marvel_exe_norm] = game.name
                                        exes_found += 1
                        
                    
                except Exception as e:
                    pass
                # Don't process the rest of the standard logic for Marvel Rivals
                continue
            
            # Special handling for VALORANT - detect actual game exe
            if "valorant" in game.name.lower():
                try:
                    game_path = Path(game.path)
                    
                    # Common VALORANT executable patterns
                    valorant_patterns = [
                        game_path / "ShooterGame" / "Binaries" / "Win64" / "VALORANT-Win64-Shipping.exe",
                        game_path / "live" / "ShooterGame" / "Binaries" / "Win64" / "VALORANT-Win64-Shipping.exe",
                        game_path / "VALORANT" / "live" / "ShooterGame" / "Binaries" / "Win64" / "VALORANT-Win64-Shipping.exe",
                        game_path / "VALORANT-Win64-Shipping.exe",
                        game_path / "VALORANT.exe",
                    ]
                    
                    # Try common patterns first
                    for pattern_path in valorant_patterns:
                        if pattern_path.exists() and pattern_path.is_file():
                            valorant_exe_norm = os.path.normpath(str(pattern_path)).lower()
                            self.exe_map[valorant_exe_norm] = game.name
                    
                    # Do a thorough recursive search for VALORANT executables
                    for root, dirs, files in os.walk(game_path):
                        depth = root[len(str(game_path)):].count(os.sep)
                        if depth > 6:  # Limit search depth
                            dirs.clear()
                            continue
                        for file in files:
                            file_lower = file.lower()
                            # Add VALORANT game executable
                            if file_lower.endswith('.exe'):
                                # Priority: Shipping executable
                                if 'valorant' in file_lower and 'shipping' in file_lower:
                                    valorant_exe = Path(root) / file
                                    valorant_exe_norm = os.path.normpath(str(valorant_exe)).lower()
                                    self.exe_map[valorant_exe_norm] = game.name
                                # Also accept VALORANT.exe
                                elif file_lower == 'valorant.exe':
                                    valorant_exe = Path(root) / file
                                    valorant_exe_norm = os.path.normpath(str(valorant_exe)).lower()
                                    self.exe_map[valorant_exe_norm] = game.name
                except Exception:
                    pass
                # Don't process the rest of the standard logic for VALORANT
                continue
            
            # Standard processing for other games
            if game.exe_path and os.path.exists(game.exe_path):
                norm_path = os.path.normpath(game.exe_path).lower()
                self.exe_map[norm_path] = game.name
                
            # Special handling for Fortnite - detect actual game exe
            if "fortnite" in game.name.lower():
                try:
                    game_path = Path(game.path)
                    
                    # Common Fortnite executable patterns
                    fortnite_patterns = [
                        game_path / "FortniteGame" / "Binaries" / "Win64" / "FortniteClient-Win64-Shipping.exe",
                        game_path / "Binaries" / "Win64" / "FortniteClient-Win64-Shipping.exe",
                        game_path / "FortniteClient-Win64-Shipping.exe",
                        game_path / "FortniteGame" / "Binaries" / "Win64" / "FortniteLauncher.exe",
                    ]
                    
                    # Try common patterns first
                    for pattern_path in fortnite_patterns:
                        if pattern_path.exists() and pattern_path.is_file():
                            fortnite_exe_norm = os.path.normpath(str(pattern_path)).lower()
                            self.exe_map[fortnite_exe_norm] = game.name
                    
                    # Do a thorough recursive search for Fortnite executables
                    for root, dirs, files in os.walk(game_path):
                        depth = root[len(str(game_path)):].count(os.sep)
                        if depth > 5:  # Limit search depth
                            dirs.clear()
                            continue
                        for file in files:
                            file_lower = file.lower()
                            # Add ANY exe that might be the game
                            if file.endswith('.exe'):
                                # Priority 1: Game client
                                if any(keyword in file_lower for keyword in ['fortniteclient', 'shipping']):
                                    fortnite_exe = Path(root) / file
                                    fortnite_exe_norm = os.path.normpath(str(fortnite_exe)).lower()
                                    self.exe_map[fortnite_exe_norm] = game.name
                                # Priority 2: Any exe in FortniteGame/Binaries folder
                                elif 'fortnitegame' in root.lower() and 'binaries' in root.lower():
                                    fortnite_exe = Path(root) / file
                                    fortnite_exe_norm = os.path.normpath(str(fortnite_exe)).lower()
                                    self.exe_map[fortnite_exe_norm] = game.name
                except Exception:
                    pass
            
            # Also add the parent directory's other executables for games with multiple EXEs
            if game.exe_path and os.path.exists(game.exe_path):
                try:
                    exe_dir = Path(game.exe_path).parent
                    for exe in exe_dir.glob("*.exe"):
                        exe_norm = os.path.normpath(str(exe)).lower()
                        if exe_norm not in self.exe_map:
                            # Only add if it's a reasonable game executable (not an installer/uninstaller)
                            exe_name = exe.stem.lower()
                            skip_patterns = ['unins', 'install', 'setup', 'crash', 'report']
                            
                            # For Marvel Rivals, ONLY accept the shipping exe, NOT launcher
                            if "marvel rivals" in game.name.lower():
                                # Must contain BOTH "shipping" AND not contain "launcher"
                                if 'shipping' not in exe_name:
                                    continue  # Skip non-shipping executables
                                if 'launcher' in exe_name:
                                    continue  # Skip launcher executables
                            # Only skip launcher for games that aren't Fortnite
                            elif "fortnite" not in game.name.lower():
                                skip_patterns.append('launcher')
                            
                            if not any(skip in exe_name for skip in skip_patterns):
                                self.exe_map[exe_norm] = game.name
                except Exception:
                    pass
                
                if game.platform == "Xbox":
                    try:
                        content_path = Path(game.path)
                        for exe in content_path.glob("*.exe"):
                            exe_norm = os.path.normpath(str(exe)).lower()
                            if exe_norm not in self.exe_map:
                                self.exe_map[exe_norm] = game.name
                    except Exception:
                        pass
        
    def start(self):
        self.active = True
        self.build_exe_map()
        threading.Thread(target=self._monitor_loop, daemon=True).start()

    def stop(self):
        self.active = False
        self.tracked_pids.clear()
        self.close_timers.clear()

    def _monitor_loop(self):
        try:
            import psutil
        except Exception:
            return
        
        while self.active:
            try:
                current_pids = set()
                active_games = set()
                
                # Process in smaller batches to reduce memory usage
                for proc in psutil.process_iter(['pid', 'exe']):
                    try:
                        pid = proc.info.get('pid')
                        exe = proc.info.get('exe')
                        
                        if not exe:
                            continue
                        
                        current_pids.add(pid)
                        try:
                            norm_exe = os.path.normpath(exe).lower()
                        except Exception:
                            continue
                        
                        if norm_exe in self.exe_map:
                            game_name = self.exe_map[norm_exe]
                            active_games.add(game_name)
                            if game_name in self.close_timers:
                                del self.close_timers[game_name]
                            if pid not in self.tracked_pids:
                                self.tracked_pids[pid] = game_name
                                if list(self.tracked_pids.values()).count(game_name) == 1:
                                    if self.twitch.config.get('enabled'):
                                        threading.Thread(target=lambda gn=game_name: self.twitch.change_category(gn), daemon=True).start()
                                    self.status_callback(f"🎮 {game_name} detected!", "#34d399")
                    except Exception:
                        pass
                
                # Clear process list from memory
                del proc # type: ignore
                gc.collect()  # Free memory after process iteration

                closed_pids = set(self.tracked_pids.keys()) - current_pids
                for pid in closed_pids:
                    game_name = self.tracked_pids.pop(pid, None)
                    if game_name:
                        if game_name not in active_games:
                            if game_name not in self.close_timers:
                                self.close_timers[game_name] = time.time()

                current_time = time.time()
                games_to_close = []
                for game_name, start_time in list(self.close_timers.items()):
                    elapsed = current_time - start_time
                    if elapsed >= 5:
                        games_to_close.append(game_name)

                for game_name in games_to_close:
                    del self.close_timers[game_name]
                    if self.twitch.config.get('enabled'):
                        threading.Thread(target=lambda: self.twitch.change_category("Just Chatting"), daemon=True).start()
                    self.status_callback(f"🔴 {game_name} closed", "#fbbf24")

                # Free memory periodically
                if len(current_pids) % 10 == 0:
                    gc.collect()
                
                time.sleep(4)  # Optimized from 3.5 to 4 seconds to reduce CPU/RAM usage
            except Exception:
                time.sleep(4)

# GUI Application
class GUI:
    def __init__(self, root):
        self.root = root
        self.root.title("Twitch Game Changer")

        # --- Tray logic moved to be persistent ---
        self.tray_icon = None
        self.is_minimized_to_tray = False # Flag to know if window is hidden
        self.app_is_closing = False      # Flag to control tray thread exit

        # Icon set up (window icon)
        try:
            icon_path = Path('icon.ico')
            if icon_path.exists():
                self.root.iconbitmap(str(icon_path))
            else:
                icon_path = Path(os.path.dirname(os.path.abspath(__file__))) / 'icon.ico'
                if icon_path.exists():
                    self.root.iconbitmap(str(icon_path))
        except Exception:
            pass

        # Window geometry
        w, h = 1250, 800
        x = (root.winfo_screenwidth() - w) // 2
        y = (root.winfo_screenheight() - h) // 2
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.minsize(1100, 700)
        self.root.configure(bg="#0a0e27")

        # Close behavior
        if TRAY_AVAILABLE:
            self.root.protocol("WM_DELETE_WINDOW", self.minimize_to_tray)
            # --- Start the persistent tray icon on launch ---
            self.start_persistent_tray()
        else:
            self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

        # Core components
        self.scanner = GameScanner()
        self.twitch = TwitchBot()
        self.monitor = None
        self.games = []
        self.filtered = []
        
        # Initialize updater
        self.updater = AutoUpdater(APP_VERSION, GITHUB_REPO, GITHUB_API_URL)

        self.setup_ui()
        self.root.after(1400, self.load_cache)
        # Auto-start monitor if Twitch is authenticated (after cache loads)
        self.root.after(1600, self.auto_start_monitor)
        # Check for updates after UI loads (non-blocking)
        self.root.after(2000, self.check_for_updates_background)
        # Start periodic token refresh checker (every 30 minutes)
        self.root.after(3000, self.start_token_refresh_checker)
    
    def create_rounded_button(self, parent, text, command, bg_color, fg_color="#ffffff", **kwargs):
        """Create a button with TRUE rounded corners using Canvas"""
        width = kwargs.get('width', 120)
        height = kwargs.get('height', 40)
        corner_radius = 8
        
        # Create canvas for rounded button
        canvas = tk.Canvas(parent, width=width, height=height, 
                          bg=parent['bg'], highlightthickness=0, cursor="hand2")
        
        # Draw rounded rectangle background
        def round_rectangle(x1, y1, x2, y2, radius, **kwargs):
            points = [
                x1+radius, y1,
                x2-radius, y1,
                x2, y1,
                x2, y1+radius,
                x2, y2-radius,
                x2, y2,
                x2-radius, y2,
                x1+radius, y2,
                x1, y2,
                x1, y2-radius,
                x1, y1+radius,
                x1, y1
            ]
            return canvas.create_polygon(points, smooth=True, **kwargs)
        
        # Create rounded background
        bg_rect = round_rectangle(2, 2, width-2, height-2, corner_radius, 
                                 fill=bg_color, outline=bg_color)
        
        # Create text
        text_item = canvas.create_text(width//2, height//2, text=text, 
                                      fill=fg_color, font=("Inter", 10, "bold"))
        
        # Hover effects
        def on_enter(e):
            active_color = kwargs.get('activebackground', '#2563eb')
            canvas.itemconfig(bg_rect, fill=active_color, outline=active_color)
        
        def on_leave(e):
            canvas.itemconfig(bg_rect, fill=bg_color, outline=bg_color)
        
        def on_click(e):
            command()
        
        canvas.bind("<Enter>", on_enter)
        canvas.bind("<Leave>", on_leave)
        canvas.bind("<Button-1>", on_click)
        
        return canvas

    def setup_ui(self):
        # Beautiful UI with modern fonts and rounded styling
        header = tk.Frame(self.root, bg="#0f1629", height=120)
        header.pack(fill="x", padx=0, pady=0)
        header.pack_propagate(False)
        header_content = tk.Frame(header, bg="#0f1629")
        header_content.pack(expand=True)
        title_frame = tk.Frame(header_content, bg="#0f1629")
        title_frame.pack()
        tk.Label(title_frame, text="🎮", font=("Segoe UI Emoji", 48), bg="#0f1629", fg="#60a5fa").pack(side="left", padx=(0, 15))
        title_text = tk.Frame(title_frame, bg="#0f1629")
        title_text.pack(side="left")
        tk.Label(title_text, text="Twitch Game Changer", font=("Inter", 32, "bold"), bg="#0f1629", fg="#ffffff").pack(anchor="w")
        
        # Version and update button container
        version_container = tk.Frame(title_text, bg="#0f1629")
        version_container.pack(anchor="w")
        tk.Label(version_container, text=f"v{APP_VERSION}", font=("Inter", 11), bg="#0f1629", fg="#6b7280").pack(side="left")
        self.update_indicator = tk.Label(version_container, text="", font=("Inter", 10, "bold"), bg="#0f1629", fg="#10b981", cursor="hand2")
        self.update_indicator.pack(side="left", padx=(10, 0))
        self.update_indicator.bind("<Button-1>", lambda e: self.show_update_dialog())
        
        tk.Label(title_text, text="Automatically change your Twitch category when you play", font=("Inter", 11), bg="#0f1629", fg="#6b7280").pack(anchor="w")

        ctrl = tk.Frame(self.root, bg="#0a0e27")
        ctrl.pack(fill="x", padx=30, pady=20)
        btn_container = tk.Frame(ctrl, bg="#0a0e27")
        btn_container.pack(side="left")
        
        # Create rounded buttons using canvas
        scan_btn = self.create_rounded_button(btn_container, "🔍 Scan", self.scan, 
                                             "#3b82f6", activebackground="#2563eb", 
                                             width=110, height=42)
        scan_btn.pack(side="left", padx=5)
        
        add_btn = self.create_rounded_button(btn_container, "➕ Add Game", self.add_manual_game,
                                            "#8b5cf6", activebackground="#7c3aed",
                                            width=130, height=42)
        add_btn.pack(side="left", padx=5)
        
        twitch_btn = self.create_rounded_button(btn_container, "📡 Twitch", self.twitch_settings,
                                               "#9146ff", activebackground="#7c3aed",
                                               width=120, height=42)
        twitch_btn.pack(side="left", padx=5)
        
        excluded_btn = self.create_rounded_button(btn_container, "🗑️ Excluded", self.show_excluded_games,
                                                 "#1f2937", activebackground="#111827",
                                                 width=130, height=42)
        excluded_btn.pack(side="left", padx=5)
        
        self.monitor_btn_canvas = self.create_rounded_button(btn_container, "⚪ Monitor", self.toggle_monitor,
                                                            "#10b981", activebackground="#059669",
                                                            width=120, height=42)
        self.monitor_btn_canvas.pack(side="left", padx=5)
        # Keep reference for text updates
        self.monitor_btn = self.monitor_btn_canvas

        search_container = tk.Frame(ctrl, bg="#0a0e27")
        search_container.pack(side="right")
        
        # Rounded search box using canvas
        search_canvas = tk.Canvas(search_container, width=320, height=44, 
                                 bg="#0a0e27", highlightthickness=0)
        search_canvas.pack(side="left", padx=(0, 10))
        
        # Draw rounded rectangle for search box
        def round_rectangle(canvas, x1, y1, x2, y2, radius, **kwargs):
            points = [x1+radius, y1, x2-radius, y1, x2, y1, x2, y1+radius,
                     x2, y2-radius, x2, y2, x2-radius, y2, x1+radius, y2,
                     x1, y2, x1, y2-radius, x1, y1+radius, x1, y1]
            return canvas.create_polygon(points, smooth=True, **kwargs)
        
        round_rectangle(search_canvas, 2, 2, 318, 42, 10, fill="#1a1f3a", outline="#1a1f3a")
        
        # Add search icon and entry inside canvas window
        search_inner = tk.Frame(search_canvas, bg="#1a1f3a")
        search_canvas.create_window(160, 22, window=search_inner)
        
        tk.Label(search_inner, text="🔎", font=("Segoe UI Emoji", 12), 
                bg="#1a1f3a", fg="#6b7280").pack(side="left", padx=(12, 5))
        self.search_var = tk.StringVar()
        self.search_var.trace("w", lambda *args: self.filter())
        search_entry = tk.Entry(search_inner, textvariable=self.search_var, 
                               font=("Inter", 11), bg="#1a1f3a", fg="#ffffff", 
                               relief="flat", width=26, borderwidth=0, 
                               insertbackground="#60a5fa")
        search_entry.pack(side="left", padx=(0, 12))

        # Rounded filter dropdown using canvas
        filter_canvas = tk.Canvas(search_container, width=190, height=44,
                                 bg="#0a0e27", highlightthickness=0)
        filter_canvas.pack(side="left")
        
        round_rectangle(filter_canvas, 2, 2, 188, 42, 10, fill="#1a1f3a", outline="#1a1f3a")
        
        # Add filter inside canvas window
        filter_inner = tk.Frame(filter_canvas, bg="#1a1f3a")
        filter_canvas.create_window(95, 22, window=filter_inner)
        
        self.platform_var = tk.StringVar(value="All Platforms")
        style = ttk.Style()
        style.theme_use('clam')
        style.configure('Modern.TCombobox', fieldbackground='#1a1f3a', background='#1a1f3a', 
                       foreground='#ffffff', borderwidth=0, arrowcolor='#6b7280', font=("Inter", 10))
        style.map('Modern.TCombobox', fieldbackground=[('readonly', '#1a1f3a')], 
                 selectbackground=[('readonly', '#1a1f3a')], selectforeground=[('readonly', '#ffffff')])
        platform_combo = ttk.Combobox(filter_inner, textvariable=self.platform_var, 
                                     values=["All Platforms", "Steam", "Epic Games", "GOG", 
                                            "Riot Games", "Battle.net", "Xbox", "Other"], 
                                     state="readonly", font=("Inter", 10), width=14, 
                                     style='Modern.TCombobox')
        platform_combo.pack(padx=12, pady=2)
        self.platform_var.trace("w", lambda *args: self.filter())

        self.status = tk.Label(self.root, text="Ready to scan", font=("Inter", 10), bg="#0a0e27", fg="#6b7280", anchor="w", padx=30, pady=8)
        self.status.pack(fill="x")

        container = tk.Frame(self.root, bg="#0a0e27")
        container.pack(fill="both", expand=True, padx=30, pady=(0, 20))
        scrollbar_frame = tk.Frame(container, bg="#0a0e27", width=12)
        scrollbar_frame.pack(side="right", fill="y", padx=(10, 0))
        scrollbar = tk.Canvas(scrollbar_frame, bg="#1a1f3a", width=8, highlightthickness=0)
        scrollbar.pack(fill="y", expand=True)
        self.canvas = tk.Canvas(container, bg="#0a0e27", highlightthickness=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        def on_configure(event):
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self.games_frame = tk.Frame(self.canvas, bg="#0a0e27")
        self.canvas_window = self.canvas.create_window((0, 0), window=self.games_frame, anchor="nw")
        self.games_frame.bind("<Configure>", on_configure)
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfig(self.canvas_window, width=e.width))
        def _on_mousewheel(event):
            self.canvas.yview_scroll(int(-1*(event.delta/120)), "units")
        self.canvas.bind_all("<MouseWheel>", _on_mousewheel)

    # ---------- scanning / UI helpers ----------
    def scan(self):
        self.status.config(text="🔄 Scanning all drives for games...", fg="#60a5fa")
        self.root.update()
        threading.Thread(target=self._do_scan, daemon=True).start()

    def _do_scan(self):
        # Preserve manually added games (those with "Other" platform)
        manual_games = [g for g in self.games if g.platform == "Other"]
        
        # Scan for new games
        scanned_games = self.scanner.scan_all()
        
        # Merge manual games with scanned games (avoid duplicates by name)
        scanned_names = {g.name.lower() for g in scanned_games}
        for manual_game in manual_games:
            if manual_game.name.lower() not in scanned_names:
                scanned_games.append(manual_game)
        
        self.games = scanned_games
        self.save_cache()
        gc.collect()
        self.root.after(0, self._finish_scan)

    def _finish_scan(self):
        self.filtered = self.games.copy()
        manual_count = len([g for g in self.games if g.platform == "Other"])
        if manual_count > 0:
            self.status.config(text=f"✅ Found {len(self.games)} games ({manual_count} manually added)", fg="#10b981")
        else:
            self.status.config(text=f"✅ Found {len(self.games)} games across all platforms", fg="#10b981")
        self.display()
        # Auto-start monitor after scan if Twitch is authenticated
        self.root.after(500, self.auto_start_monitor)

    def filter(self):
        search = self.search_var.get().lower().strip()
        platform = self.platform_var.get()
        
        # If no games loaded yet, show a helpful message
        if not self.games:
            self.status.config(text="⚠️ No games loaded - please scan first!", fg="#f59e0b")
            self.filtered = []
            self.display()
            return
        
        # Apply filters
        self.filtered = [g for g in self.games if search in g.name.lower() and (platform == "All Platforms" or g.platform == platform)]
        
        # Update status with search results
        if search or platform != "All Platforms":
            total = len(self.games)
            found = len(self.filtered)
            if found == 0:
                self.status.config(text=f"🔍 No games match your search (0/{total})", fg="#f59e0b")
            else:
                self.status.config(text=f"🔍 Showing {found} of {total} games", fg="#60a5fa")
        else:
            self.status.config(text=f"✅ Showing all {len(self.games)} games", fg="#10b981")
        
        self.display()

    def display(self):
        # Clear existing widgets
        for w in self.games_frame.winfo_children():
            w.destroy()
        gc.collect()  # Free memory from destroyed widgets
        
        if not self.filtered:
            empty_frame = tk.Frame(self.games_frame, bg="#0a0e27")
            empty_frame.pack(expand=True, fill="both", pady=100)
            tk.Label(empty_frame, text="📂", font=("Segoe UI Emoji", 64), bg="#0a0e27", fg="#374151").pack()
            tk.Label(empty_frame, text="No games found", font=("Inter", 16, "bold"), bg="#0a0e27", fg="#6b7280").pack(pady=(10, 5))
            tk.Label(empty_frame, text="Click 'Scan' to discover your games", font=("Inter", 11), bg="#0a0e27", fg="#4b5563").pack()
            return
        colors = {"Steam": "#1b2838", "Epic Games": "#000000", "GOG": "#86328a", "EA/Origin": "#f56300", "Riot Games": "#d13639", "Xbox": "#107c10", "Battle.net": "#148eff"}
        for game in self.filtered:
            # Create canvas for rounded card
            card_container = tk.Frame(self.games_frame, bg="#0a0e27")
            card_container.pack(fill="x", pady=6)
            
            # Get card width dynamically
            card_width = 1150  # Approximate width
            card_height = 80
            
            # Create canvas for rounded rectangle
            card_canvas = tk.Canvas(card_container, width=card_width, height=card_height,
                                   bg="#0a0e27", highlightthickness=0)
            card_canvas.pack(fill="x", padx=2)
            
            # Draw rounded rectangle
            def round_rectangle(canvas, x1, y1, x2, y2, radius, **kwargs):
                points = [x1+radius, y1, x2-radius, y1, x2, y1, x2, y1+radius,
                         x2, y2-radius, x2, y2, x2-radius, y2, x1+radius, y2,
                         x1, y2, x1, y2-radius, x1, y1+radius, x1, y1]
                return canvas.create_polygon(points, smooth=True, **kwargs)
            
            # Background with rounded corners
            round_rectangle(card_canvas, 4, 2, card_width-4, card_height-2, 12, 
                          fill="#151b2e", outline="#151b2e")
            
            # Accent bar (rounded on left side)
            accent_color = colors.get(game.platform, "#4b5563")
            card_canvas.create_rectangle(6, 6, 12, card_height-6, 
                                        fill=accent_color, outline=accent_color)
            
            # Create frame inside canvas for content
            content_frame = tk.Frame(card_canvas, bg="#151b2e")
            card_canvas.create_window(580, card_height//2, window=content_frame, width=card_width-100)
            
            # Content layout
            content_left = tk.Frame(content_frame, bg="#151b2e")
            content_left.pack(side="left", fill="both", expand=True, padx=(30, 20))
            
            # Game name with Inter font
            tk.Label(content_left, text=game.name, font=("Inter", 13, "bold"), 
                    bg="#151b2e", fg="#f3f4f6", anchor="w").pack(anchor="w", pady=(10, 4))
            
            # Platform badge(s) with rounded corners - supports multiple platforms
            # Handle multiple platforms (e.g., "Epic Games + Loading Bay + Steam")
            platforms = game.platform.split(" + ") if " + " in game.platform else [game.platform]
            
            # Container for badges
            badge_container = tk.Frame(content_left, bg="#151b2e")
            badge_container.pack(anchor="w", pady=(0, 10))
            
            for idx, platform in enumerate(platforms):
                # Determine badge width based on text length
                badge_width = max(70, len(platform) * 8 + 20)
                
                badge_canvas = tk.Canvas(badge_container, width=badge_width, height=24, 
                                       bg="#151b2e", highlightthickness=0)
                badge_canvas.pack(side="left", padx=(0, 6) if idx < len(platforms) - 1 else 0)
                
                badge_color = colors.get(platform, "#4b5563")
                round_rectangle(badge_canvas, 0, 0, badge_width-2, 22, 6, 
                              fill=badge_color, outline=badge_color)
                badge_canvas.create_text(badge_width//2, 11, text=platform, fill="#ffffff", 
                                       font=("Inter", 8, "bold"))
            
            # Remove button with rounded corners
            remove_canvas = tk.Canvas(content_frame, width=50, height=40, 
                                    bg="#151b2e", highlightthickness=0, cursor="hand2")
            remove_canvas.pack(side="right", padx=20)
            
            # Draw rounded remove button
            remove_bg = round_rectangle(remove_canvas, 2, 4, 48, 36, 8, 
                                      fill="#ef4444", outline="#ef4444")
            remove_text = remove_canvas.create_text(25, 20, text="✕", fill="#ffffff", 
                                                   font=("Inter", 12, "bold"))
            
            # Hover effects for remove button
            def make_hover_handlers(canvas, bg_id):
                def on_enter(e):
                    canvas.itemconfig(bg_id, fill="#dc2626", outline="#dc2626")
                def on_leave(e):
                    canvas.itemconfig(bg_id, fill="#ef4444", outline="#ef4444")
                def on_click(e, g=game):
                    self.remove(g)
                return on_enter, on_leave, on_click
            
            enter, leave, click = make_hover_handlers(remove_canvas, remove_bg)
            remove_canvas.bind("<Enter>", enter)
            remove_canvas.bind("<Leave>", leave)
            remove_canvas.bind("<Button-1>", click)

    def remove(self, game):
        if messagebox.askyesno("Remove Game", f"Remove '{game.name}' from library?"):
            self.scanner.exclude(game.name)
            self.games = [g for g in self.games if g.name != game.name]
            self.filtered = [g for g in self.filtered if g.name != game.name]
            self.save_cache()
            self.display()
            self.status.config(text=f"❌ Removed {game.name}", fg="#f59e0b")

    def update_monitor_button(self, text, bg_color):
        """Update the monitor canvas button"""
        # Clear and redraw the canvas button
        self.monitor_btn_canvas.delete("all")
        width = 120
        height = 42
        corner_radius = 8
        
        # Draw rounded rectangle
        def round_rectangle(x1, y1, x2, y2, radius, **kwargs):
            points = [x1+radius, y1, x2-radius, y1, x2, y1, x2, y1+radius,
                     x2, y2-radius, x2, y2, x2-radius, y2, x1+radius, y2,
                     x1, y2, x1, y2-radius, x1, y1+radius, x1, y1]
            return self.monitor_btn_canvas.create_polygon(points, smooth=True, **kwargs)
        
        round_rectangle(2, 2, width-2, height-2, corner_radius, fill=bg_color, outline=bg_color)
        self.monitor_btn_canvas.create_text(width//2, height//2, text=text, 
                                           fill="#ffffff", font=("Inter", 10, "bold"))
    
    def toggle_monitor(self):
        if self.monitor and self.monitor.active:
            self.monitor.stop()
            self.monitor = None
            self.update_monitor_button("⚪ Monitor", "#10b981")
            self.status.config(text="Monitor stopped", fg="#6b7280")
        else:
            if not self.games:
                messagebox.showwarning("No Games", "Please scan for games first!")
                return
            self.monitor = GameMonitor(self.games, self.twitch, self.update_status)
            self.monitor.start()
            self.update_monitor_button("🟢 Active", "#ef4444")
            self.status.config(text="🔴 Monitoring active - detecting game launches", fg="#10b981")
    
    def auto_start_monitor(self):
        """Automatically start monitor if Twitch is authenticated and games are loaded"""
        # Only auto-start if:
        # 1. Twitch is authenticated and enabled
        # 2. Games have been loaded (from cache or scan)
        # 3. Monitor is not already running
        if self.twitch.is_authenticated() and self.games and not (self.monitor and self.monitor.active):
            try:
                self.monitor = GameMonitor(self.games, self.twitch, self.update_status)
                self.monitor.start()
                self.update_monitor_button("🟢 Active", "#ef4444")
                
                # Show different message based on startup mode
                if STARTUP_MODE:
                    self.status.config(text="✅ Auto-monitoring started (Twitch authenticated)", fg="#10b981")
                else:
                    self.status.config(text="✅ Auto-monitoring started - Twitch is ready!", fg="#10b981")
            except Exception as e:
                # Silently fail if auto-start doesn't work
                pass

    def update_status(self, text, color):
        self.root.after(0, lambda: self.status.config(text=text, fg=color))

    # ---------- Twitch settings UI ----------
    def twitch_settings(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("Twitch Settings")
        dialog.geometry("550x450")
        dialog.configure(bg="#0f1629")
        dialog.transient(self.root)
        dialog.grab_set()
        tk.Label(dialog, text="📡 Twitch Integration", font=("Inter", 18, "bold"), bg="#0f1629", fg="#60a5fa").pack(pady=20)
        tk.Label(dialog, text="Automatically changes your stream category when you launch games", font=("Inter", 10), bg="#0f1629", fg="#9ca3af", justify="center", wraplength=450).pack(pady=10)
        
        # Perpetual auth notice
        info_frame = tk.Frame(dialog, bg="#1a1f3a")
        info_frame.pack(pady=15, padx=40, fill="x")
        tk.Label(info_frame, text="🔐 Authenticate Once - Works Forever!", font=("Inter", 11, "bold"), bg="#1a1f3a", fg="#10b981").pack(pady=8)
        tk.Label(info_frame, text="Your authentication will never expire!\nTokens refresh automatically every 2-3 hours.", font=("Inter", 9), bg="#1a1f3a", fg="#9ca3af", justify="center").pack(pady=(0, 8))
        
        form = tk.Frame(dialog, bg="#0f1629")
        form.pack(pady=20, padx=40)
        tk.Label(form, text="Channel Name:", bg="#0f1629", fg="#ffffff", font=("Inter", 11)).grid(row=0, column=0, sticky="w", pady=15)
        channel_entry = tk.Entry(form, font=("Inter", 11), bg="#1a1f3a", fg="#ffffff", width=30, borderwidth=0, relief="flat")
        channel_entry.grid(row=0, column=1, pady=15, ipady=8, padx=10)
        channel_entry.insert(0, self.twitch.config.get('channel_name', ''))
        enabled_var = tk.BooleanVar(value=self.twitch.config.get('enabled', False))
        tk.Checkbutton(form, text="Enable automatic category changes", variable=enabled_var, font=("Inter", 10), bg="#0f1629", fg="#ffffff", selectcolor="#1a1f3a", activebackground="#0f1629", activeforeground="#ffffff").grid(row=1, column=0, columnspan=2, pady=15)
        btn_frame = tk.Frame(dialog, bg="#0f1629")
        btn_frame.pack(pady=20)

        def authenticate():
            channel = channel_entry.get().strip()
            # Channel name is optional - it will be fetched automatically from Twitch!
            # Just use placeholder if empty
            if not channel:
                channel = "authenticating"  # Temporary placeholder
            
            self.twitch.update_config(channel, True)
            auth_btn.config(text="Authenticating...", state="disabled")
            dialog.update()
            
            def do_auth():
                # Authenticate first, then get user info (which includes channel name)
                ok = self.twitch.authenticate() and self.twitch.get_user_id()
                self.root.after(0, lambda: auth_btn.config(text="🔐 Authenticate", state="normal"))
                
                if ok:
                    # Update the channel entry with the fetched channel name
                    fetched_channel = self.twitch.config.get('channel_name', '')
                    if fetched_channel and fetched_channel != "authenticating":
                        channel_entry.delete(0, tk.END)
                        channel_entry.insert(0, fetched_channel)
                    
                    dialog.destroy()
                    self.root.after(0, lambda: messagebox.showinfo(
                        "Success", 
                        f"✅ Authenticated successfully!\n\nChannel: {fetched_channel}\n\nYour tokens will refresh automatically every 2-3 hours.\nYou'll never need to re-authenticate! 🎉"
                    ))
                else:
                    self.root.after(0, lambda: messagebox.showerror(
                        "Failed", 
                        "❌ Authentication failed!\n\nPlease try again.\n"
                    ))

            threading.Thread(target=do_auth, daemon=True).start()

        auth_btn = tk.Button(btn_frame, text="🔐 Authenticate", command=authenticate, font=("Inter", 11, "bold"), bg="#9146ff", fg="#ffffff", relief="flat", padx=25, pady=10, cursor="hand2", borderwidth=0)
        auth_btn.pack(side="left", padx=5)

        def save():
            self.twitch.update_config(channel_entry.get().strip(), enabled_var.get())
            dialog.destroy()

        tk.Button(btn_frame, text="💾 Save", command=save, font=("Inter", 11, "bold"), bg="#3b82f6", fg="#ffffff", relief="flat", padx=30, pady=10, cursor="hand2", borderwidth=0).pack(side="left", padx=5)
        tk.Button(btn_frame, text="Cancel", command=dialog.destroy, font=("Inter", 11), bg="#374151", fg="#ffffff", relief="flat", padx=30, pady=10, cursor="hand2", borderwidth=0).pack(side="left", padx=5)
        tk.Label(dialog, text="💡 Channel name is optional - it will be fetched automatically!", font=("Inter", 9), bg="#0f1629", fg="#6b7280").pack(pady=(0, 10))

    def add_manual_game(self):
        """Manual game adder dialog"""
        from tkinter import filedialog
        
        dialog = tk.Toplevel(self.root)
        dialog.title("Add Game Manually")
        dialog.geometry("600x400")
        dialog.resizable(False, False)  # Disable resizing
        dialog.configure(bg="#0f1629")
        dialog.transient(self.root)
        dialog.grab_set()
        
        tk.Label(dialog, text="➕ Add Game Manually", font=("Segoe UI", 18, "bold"), bg="#0f1629", fg="#8b5cf6").pack(pady=20)
        tk.Label(dialog, text="Add a game that wasn't detected by the automatic scan", font=("Segoe UI", 10), bg="#0f1629", fg="#9ca3af", justify="center", wraplength=450).pack(pady=10)
        
        form = tk.Frame(dialog, bg="#0f1629")
        form.pack(pady=20, padx=40)
        
        # Game name input
        tk.Label(form, text="Game Name:", bg="#0f1629", fg="#ffffff", font=("Segoe UI", 11)).grid(row=0, column=0, sticky="w", pady=15)
        name_entry = tk.Entry(form, font=("Segoe UI", 11), bg="#1a1f3a", fg="#ffffff", width=30, borderwidth=0, relief="flat")
        name_entry.grid(row=0, column=1, pady=15, ipady=8, padx=10)
        
        # Game folder input
        tk.Label(form, text="Game Folder:", bg="#0f1629", fg="#ffffff", font=("Segoe UI", 11)).grid(row=1, column=0, sticky="w", pady=15)
        folder_frame = tk.Frame(form, bg="#0f1629")
        folder_frame.grid(row=1, column=1, pady=15)
        
        folder_var = tk.StringVar()
        folder_entry = tk.Entry(folder_frame, textvariable=folder_var, font=("Segoe UI", 10), bg="#1a1f3a", fg="#ffffff", borderwidth=0, relief="flat", state="readonly", width=28)
        folder_entry.pack(side="left", ipady=8, padx=(0, 5))
        
        def browse_folder():
            folder = filedialog.askdirectory(title="Select Game Folder")
            if folder:
                folder_var.set(folder)
        
        tk.Button(folder_frame, text="Browse", command=browse_folder, font=("Segoe UI", 9, "bold"), bg="#3b82f6", fg="#ffffff", relief="flat", padx=15, pady=6, cursor="hand2", borderwidth=0).pack(side="right")
        
        btn_frame = tk.Frame(dialog, bg="#0f1629")
        btn_frame.pack(pady=20)
        
        def add_game():
            name = name_entry.get().strip()
            folder = folder_var.get().strip()
            
            if not name:
                messagebox.showwarning("Missing Info", "Please enter a game name!")
                return
            
            if not folder:
                messagebox.showwarning("Missing Info", "Please select a game folder!")
                return
            
            if not os.path.exists(folder):
                messagebox.showerror("Invalid Folder", "The selected folder doesn't exist!")
                return
            
            # Look for .exe files in the folder
            exe_found = None
            try:
                folder_path = Path(folder)
                skip_patterns = ['unins', 'install', 'setup', 'crash', 'report', 'redist', 'dotnet', 'directx', 'vcredist', 'unity', 'unreal']
                
                # First check root folder
                exes = [e for e in folder_path.glob("*.exe") if not any(skip in e.stem.lower() for skip in skip_patterns)]
                if exes:
                    exe_found = exes[0]
                else:
                    # Search subdirectories (max depth 3)
                    for root, dirs, files in os.walk(folder_path):
                        depth = root[len(str(folder_path)):].count(os.sep)
                        if depth > 3:
                            dirs.clear()
                            continue
                        exe_files = [f for f in files if f.endswith('.exe') and not any(skip in f.lower() for skip in skip_patterns)]
                        if exe_files:
                            exe_found = Path(root) / exe_files[0]
                            break
            except Exception:
                pass
            
            # Add the game with "Other" category
            new_game = Game(name, folder, "Other", str(exe_found) if exe_found else "")
            self.games.append(new_game)
            self.filtered.append(new_game)
            self.save_cache()
            self.display()
            
            # Update monitor if active
            if self.monitor and self.monitor.active:
                self.monitor.games = self.games
                self.monitor.build_exe_map()
            
            self.status.config(text=f"✅ Added '{name}' to your library", fg="#10b981")
            dialog.destroy()
        
        tk.Button(btn_frame, text="➕ Add Game", command=add_game, font=("Segoe UI", 11, "bold"), bg="#8b5cf6", fg="#ffffff", relief="flat", padx=25, pady=10, cursor="hand2", borderwidth=0).pack(side="left", padx=5)
        tk.Button(btn_frame, text="Cancel", command=dialog.destroy, font=("Segoe UI", 11), bg="#374151", fg="#ffffff", relief="flat", padx=30, pady=10, cursor="hand2", borderwidth=0).pack(side="left", padx=5)

    def show_excluded_games(self):
        excluded_list = self.scanner.get_excluded_list()
        dialog = tk.Toplevel(self.root)
        dialog.title("Excluded Games")
        dialog.geometry("600x500")
        dialog.configure(bg="#0f1629")
        dialog.transient(self.root)
        dialog.grab_set()
        tk.Label(dialog, text="🗑️ Excluded Games", font=("Segoe UI", 18, "bold"), bg="#0f1629", fg="#ef4444").pack(pady=20)
        if not excluded_list:
            tk.Label(dialog, text="No excluded games", font=("Segoe UI", 12), bg="#0f1629", fg="#6b7280").pack(pady=50)
            tk.Button(dialog, text="Close", command=dialog.destroy, font=("Segoe UI", 11, "bold"), bg="#374151", fg="#ffffff", relief="flat", padx=30, pady=10, cursor="hand2", borderwidth=0).pack(pady=20)
            return
        tk.Label(dialog, text=f"These games were removed from your library ({len(excluded_list)} total)", font=("Segoe UI", 10), bg="#0f1629", fg="#9ca3af", wraplength=500).pack(pady=(0, 15))
        list_container = tk.Frame(dialog, bg="#0f1629")
        list_container.pack(fill="both", expand=True, padx=30, pady=(0, 20))
        canvas = tk.Canvas(list_container, bg="#1a1f3a", highlightthickness=0)
        scrollbar = tk.Scrollbar(list_container, orient="vertical", command=canvas.yview)
        scrollable_frame = tk.Frame(canvas, bg="#1a1f3a")
        scrollable_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        for game_name in excluded_list:
            item_frame = tk.Frame(scrollable_frame, bg="#151b2e", highlightthickness=1, highlightbackground="#2a2f4a")
            item_frame.pack(fill="x", padx=10, pady=5)
            tk.Label(item_frame, text=game_name, font=("Segoe UI", 11), bg="#151b2e", fg="#f3f4f6", anchor="w").pack(side="left", padx=15, pady=12)
            def restore_game(name=game_name):
                if messagebox.askyesno("Restore Game", f"Restore '{name}' to your library?\n\nYou'll need to rescan to see it."):
                    if self.scanner.unexclude(name):
                        self.status.config(text=f"✅ Restored {name} - please rescan", fg="#10b981")
                        dialog.destroy()
                        self.show_excluded_games()
            tk.Button(item_frame, text="↩️ Restore", command=restore_game, font=("Segoe UI", 9, "bold"), bg="#10b981", fg="#ffffff", activebackground="#059669", relief="flat", padx=15, pady=6, cursor="hand2", borderwidth=0).pack(side="right", padx=10)
        tk.Button(dialog, text="Close", command=dialog.destroy, font=("Segoe UI", 11, "bold"), bg="#374151", fg="#ffffff", relief="flat", padx=30, pady=10, cursor="hand2", borderwidth=0).pack(pady=(0, 20))

    def save_cache(self):
        try:
            # Include alt_paths for multi-platform games
            data = [
                {
                    'name': g.name, 
                    'path': g.path, 
                    'platform': g.platform, 
                    'exe_path': g.exe_path,
                    'alt_paths': g.alt_paths if hasattr(g, 'alt_paths') else []
                } 
                for g in self.games
            ]
            with open(GAMES_CACHE_FILE, 'w') as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass

    def load_cache(self):
        try:
            if GAMES_CACHE_FILE.exists():
                with open(GAMES_CACHE_FILE, 'r') as f:
                    data = json.load(f)
                    # Load games with alt_paths for multi-platform support
                    self.games = [
                        Game(
                            g['name'], 
                            g['path'], 
                            g['platform'], 
                            g.get('exe_path', ''),
                            g.get('alt_paths', [])  # ✅ Load alternate paths!
                        ) 
                        for g in data
                    ]
                    self.filtered = self.games.copy()
                    if self.games:
                        self.display()
                        self.status.config(text=f"✅ Loaded {len(self.games)} games from cache", fg="#10b981")
        except Exception:
            pass

    # ---------- tray / icon (MODIFIED FOR PERSISTENT TRAY) ----------
    def create_tray_icon_image(self):
        """Always use the real icon.ico for the tray icon."""
        try:
            from PIL import Image
            icon_path = Path("icon.ico")
            if not icon_path.exists():
                icon_path = Path(os.path.dirname(os.path.abspath(__file__))) / "icon.ico"
            if icon_path.exists():
                image = Image.open(icon_path).convert("RGBA")
                image = image.resize((32, 32), Image.LANCZOS)  # type: ignore
                return image
            else:
                return None
        except Exception:
            return None

    def start_persistent_tray(self):
        """Creates and runs the persistent tray icon in a thread."""
        if not TRAY_AVAILABLE or pystray is None or item is None:
            return

        image = self.create_tray_icon_image()
        menu = pystray.Menu(
            item('Show', self.show_window, default=True),
            item('Monitor Status', self.show_monitor_status),
            pystray.Menu.SEPARATOR,
            item('Exit', self.quit_app)
        )
        
        try:
            self.tray_icon = pystray.Icon("twitch_game_changer", image, "Twitch Game Changer", menu)
        except Exception:
            self.tray_icon = pystray.Icon("twitch_game_changer", None, "Twitch Game Changer", menu)

        def start_tray_loop():
            # keep trying to run the tray icon; if run() exits due to Explorer restart, recreate & rerun
            while not self.app_is_closing:
                try:
                    # run will block until stop(); if system explorer restarts it may raise/exit
                    self.tray_icon.run() # type: ignore
                    # if run returns normally (stop called), break
                    break
                except Exception:
                    # short pause and recreate the icon object if app is not closing
                    time.sleep(1.0)
                    if self.app_is_closing:
                        break
                    try:
                        image2 = self.create_tray_icon_image()
                        self.tray_icon = pystray.Icon("twitch_game_changer", image2, "Twitch Game Changer", menu) # type: ignore
                    except Exception:
                        # if recreation fails, sleep and retry
                        time.sleep(1.0)
                        continue

        threading.Thread(target=start_tray_loop, daemon=True).start()

    def minimize_to_tray(self):
        """Hides the window. Called by WM_DELETE_WINDOW."""
        self.is_minimized_to_tray = True
        self.root.withdraw()

    def show_window(self, icon=None, item=None):
        """Shows the window. Called by tray icon menu."""
        self.is_minimized_to_tray = False
        # --- No longer stops the icon ---
        self.root.after(0, self.root.deiconify)
        self.root.after(0, self.root.lift)
        self.root.after(0, self.root.focus_force)

    def show_monitor_status(self, icon=None, item=None):
        if self.monitor and self.monitor.active:
            status = "🟢 Monitor is ACTIVE\nDetecting game launches..."
        else:
            status = "⚪ Monitor is INACTIVE\nGames are not being tracked"
        def show_msg():
            messagebox.showinfo("Monitor Status", status)
        self.root.after(0, show_msg)

    def quit_app(self, icon=None, item=None):
        """Cleanly exits the entire application."""
        self.app_is_closing = True # Signal tray thread to exit
        
        try:
            if self.monitor and self.monitor.active:
                self.monitor.stop()
        except Exception:
            pass
        
        try:
            if self.tray_icon:
                self.tray_icon.stop()
        except Exception:
            pass
        
        self.root.after(0, self.root.destroy)

    def check_for_updates_background(self):
        """Check for updates in background without blocking UI"""
        def check():
            try:
                # Only check if enough time has passed
                if not self.updater.should_check_for_updates():
                    return
                
                update_info = self.updater.check_for_updates()
                self.updater.save_last_check()
                
                if update_info.get('available'):
                    # Update available - show indicator
                    def show_indicator():
                        self.update_indicator.config(text="🔔 Update Available!", fg="#10b981")
                        self.pending_update = update_info # type: ignore
                    self.root.after(0, show_indicator)
            except Exception:
                pass
        
        # Run in background thread
        threading.Thread(target=check, daemon=True).start()
    
    def start_token_refresh_checker(self):
        """Periodically check and refresh Twitch tokens every 15 minutes.
        Refreshes tokens proactively at 3 hours (before 4-hour expiration).
        This allows refresh tokens to work indefinitely!"""
        def check_and_refresh():
            try:
                if self.twitch.is_authenticated():
                    result = self.twitch.ensure_token_valid()
            except Exception as e:
                pass
        
        # Check tokens now
        threading.Thread(target=check_and_refresh, daemon=True).start()
        
        # Schedule next check in 15 minutes (900000 milliseconds)
        self.root.after(900000, self.start_token_refresh_checker)
    
    def show_update_dialog(self):
        """Show update dialog with release notes and install option"""
        # Check if there's a pending update
        if not hasattr(self, 'pending_update'):
            # Manual check
            self.status.config(text="🔍 Checking for updates...", fg="#60a5fa")
            
            def check_and_show():
                update_info = self.updater.check_for_updates()
                
                def show_result():
                    if update_info.get('available'):
                        self.pending_update = update_info # type: ignore
                        self._display_update_dialog(update_info)
                    else:
                        self.status.config(text=f"✅ You're on the latest version (v{APP_VERSION})", fg="#10b981")
                        messagebox.showinfo("No Updates", f"You're already running the latest version!\n\nCurrent version: v{APP_VERSION}")
                
                self.root.after(0, show_result)
            
            threading.Thread(target=check_and_show, daemon=True).start()
        else:
            self._display_update_dialog(self.pending_update) # type: ignore
    
    def _display_update_dialog(self, update_info):
        """Display the actual update dialog"""
        dialog = tk.Toplevel(self.root)
        dialog.title("Update Available")
        dialog.geometry("700x700")
        dialog.resizable(False, False)  # Disable resizing
        dialog.configure(bg="#0f1629")
        dialog.transient(self.root)
        dialog.grab_set()
        
        # Header
        tk.Label(dialog, text="🎉 Update Available!", font=("Segoe UI", 16, "bold"), bg="#0f1629", fg="#10b981").pack(pady=15)
        
        # Version info
        version_frame = tk.Frame(dialog, bg="#0f1629")
        version_frame.pack(pady=8)
        tk.Label(version_frame, text=f"Current: v{APP_VERSION}", font=("Segoe UI", 10), bg="#0f1629", fg="#9ca3af").pack()
        tk.Label(version_frame, text=f"New: v{update_info['version']}", font=("Segoe UI", 12, "bold"), bg="#0f1629", fg="#10b981").pack()
        
        # Release notes
        tk.Label(dialog, text="📝 What's New:", font=("Segoe UI", 11, "bold"), bg="#0f1629", fg="#ffffff").pack(pady=(15, 8))
        
        notes_frame = tk.Frame(dialog, bg="#1a1f3a", highlightthickness=1, highlightbackground="#2a2f4a")
        notes_frame.pack(fill="both", expand=True, padx=25, pady=(0, 15))
        
        notes_text = tk.Text(notes_frame, font=("Segoe UI", 9), bg="#1a1f3a", fg="#e5e7eb", 
                            wrap="word", relief="flat", padx=12, pady=12, height=8)
        notes_scrollbar = tk.Scrollbar(notes_frame, command=notes_text.yview)
        notes_text.config(yscrollcommand=notes_scrollbar.set)
        notes_scrollbar.pack(side="right", fill="y")
        notes_text.pack(side="left", fill="both", expand=True)
        
        # Insert release notes
        release_notes = update_info.get('release_notes', 'No release notes available.')
        notes_text.insert("1.0", release_notes)
        notes_text.config(state="disabled")
        
        # Status label
        status_label = tk.Label(dialog, text="", font=("Segoe UI", 9), bg="#0f1629", fg="#60a5fa")
        status_label.pack(pady=8)
        
        # Buttons
        btn_frame = tk.Frame(dialog, bg="#0f1629")
        btn_frame.pack(pady=15)
        
        def install_update():
            if not update_info.get('download_url'):
                messagebox.showerror("Error", "No download URL available for this update.")
                return
            
            # Disable buttons during download
            install_btn.config(state="disabled")
            later_btn.config(state="disabled")
            
            def update_callback(message):
                status_label.config(text=message)
            
            def do_install():
                success = self.updater.download_and_install_update(
                    update_info['download_url'], 
                    callback=update_callback
                )
                
                if success:
                    # Installer will handle closing and restarting
                    def close_app():
                        status_label.config(text="✅ Update will install shortly...")
                        self.root.after(2000, lambda: self.quit_app())
                    self.root.after(0, close_app)
                else:
                    def re_enable():
                        install_btn.config(state="normal")
                        later_btn.config(state="normal")
                        status_label.config(text="❌ Update failed. Please try again.", fg="#ef4444")
                    self.root.after(0, re_enable)
            
            threading.Thread(target=do_install, daemon=True).start()
        
        install_btn = tk.Button(btn_frame, text="⬇️ Install Update", command=install_update, 
                               font=("Segoe UI", 10, "bold"), bg="#10b981", fg="#ffffff", 
                               activebackground="#059669", relief="flat", padx=25, pady=8, 
                               cursor="hand2", borderwidth=0)
        install_btn.pack(side="left", padx=4)
        
        later_btn = tk.Button(btn_frame, text="Later", command=dialog.destroy, 
                             font=("Segoe UI", 10), bg="#374151", fg="#ffffff", 
                             relief="flat", padx=25, pady=8, cursor="hand2", borderwidth=0)
        later_btn.pack(side="left", padx=4)
        
        # View on GitHub button
        if update_info.get('html_url'):
            def open_github():
                import webbrowser
                webbrowser.open(update_info['html_url'])
            
            tk.Button(btn_frame, text="View on GitHub", command=open_github, 
                     font=("Segoe UI", 8), bg="#1f2937", fg="#9ca3af", 
                     relief="flat", padx=18, pady=6, cursor="hand2", borderwidth=0).pack(side="left", padx=4)

    def on_closing(self):
        """Fallback for non-tray systems, or if tray fails."""
        if self.monitor and self.monitor.active:
            if messagebox.askyesno("Monitor Active", "Game monitor is active. Exit anyway?\n\nThis will stop tracking your games."):
                self.monitor.stop()
                self.root.destroy()
        else:
            self.root.destroy()

# Application Entry Point
def main():
    root = tk.Tk()
    app = GUI(root)

    # minimize on startup only if flagged
    if STARTUP_MODE and hasattr(app, "minimize_to_tray"):
        # The tray icon is already running, so just hide the window
        root.after(800, app.minimize_to_tray)

    root.mainloop()

if __name__ == "__main__":
    main()
