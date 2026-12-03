from pathlib import Path
import secrets
import os

path = Path('.env')
text = Path('.env.example').read_text().replace('GRAPHOPS_OPERATOR_KEY=\n','GRAPHOPS_OPERATOR_KEY='+secrets.token_urlsafe(32)+'\n').replace('GRAPHOPS_VIEWER_KEY=\n','GRAPHOPS_VIEWER_KEY='+secrets.token_urlsafe(32)+'\n')
with os.fdopen(os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),'w') as f:
    f.write(text)
print('Created .env with unique viewer and operator keys. Keep it private.')
