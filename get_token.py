# get_token.py - Generatore automatico Refresh Token Google OAuth
from google_auth_oauthlib.flow import InstalledAppFlow

# Inserisci qui sotto i tuoi dati copiati da Google Cloud
CLIENT_ID = "IL_TUO_CLIENT_ID"
CLIENT_SECRET = "IL_TUO_CLIENT_SECRET"

SCOPES = ["https://www.googleapis.com/auth/drive"]

def main():
    # Crea il flusso di autorizzazione locale
    flow = InstalledAppFlow.from_client_config(
        {
            "installed": {
                "client_id": CLIENT_ID,
                "client_secret": CLIENT_SECRET,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": ["http://localhost"]
            }
        },
        scopes=SCOPES
    )
    
    # Avvia un server locale temporaneo per catturare il login del browser
    cred = flow.run_local_server(port=0)
    
    print("\n" + "="*50)
    print("IL TUO REFRESH TOKEN DA COPIARE NEI SECRETS:")
    print("="*50)
    print(cred.refresh_token)
    print("="*50 + "\n")

if __name__ == "__main__":
    main()
