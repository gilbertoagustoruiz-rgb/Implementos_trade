import os
import re
import secrets
from fastapi import FastAPI, HTTPException, Depends
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, StrictInt
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

app = FastAPI(title="Implementos Trade - pruebas", docs_url=None, redoc_url=None, openapi_url=None)
security = HTTPBasic()
CATALOGO = [
("Pantalón Drill",42,2,7),("Polo Rojo",27,2,7),("Casaca",72,1,3),
("Botas de Seguridad",65,1,3),("Pantalón de vestir",70,2,7),
("Blusa o camisa",46,2,7),("Saco de vestir",148,1,3),
("Corbata",18,1,3),("Folder rojo Paraíso",80,1,1),
("Fotocheck con Lanyard",12,1,3),("Casco blanco con barbiquejo",17,1,1),
("Guantes de seguridad",6,3,3),("Arnés",113,1,1)]
REQUIRED = ("GOOGLE_CLIENT_ID","GOOGLE_CLIENT_SECRET","GOOGLE_REFRESH_TOKEN","GOOGLE_SPREADSHEET_ID","GOOGLE_PDF_FOLDER_ID","GOOGLE_PHOTOS_FOLDER_ID")
def auth(c: HTTPBasicCredentials = Depends(security)):
    key = os.getenv("APP_SECRET_KEY","")
    if not key or not secrets.compare_digest(c.username.encode(),b"admin") or not secrets.compare_digest(c.password.encode(),key.encode()):
        raise HTTPException(401,"No autorizado",headers={"WWW-Authenticate":"Basic"})
def google(service,version):
    if not all(os.getenv(k) for k in REQUIRED):
        raise HTTPException(503,"Google no configurado")
    cred = Credentials(None,refresh_token=os.environ["GOOGLE_REFRESH_TOKEN"],token_uri="https://oauth2.googleapis.com/token",client_id=os.environ["GOOGLE_CLIENT_ID"],client_secret=os.environ["GOOGLE_CLIENT_SECRET"])
    return build(service,version,credentials=cred,cache_discovery=False)
class Item(BaseModel):
    indice: StrictInt
    cantidad: StrictInt
    talla: str = ""
class Cargo(BaseModel):
    dni: str
    contexto: str
    items: list[Item]
def calcular(c):
    if not re.fullmatch(r"[0-9]{8}",c.dni) or c.contexto not in ("ENTREGA","DEVOLUCIÓN") or not c.items:
        raise HTTPException(422,"Cargo inválido")
    seen=set()
    total=0
    for i in c.items:
        if i.indice in seen or not 0<=i.indice<len(CATALOGO):
            raise HTTPException(422,"Implemento inválido o duplicado")
        seen.add(i.indice)
        _,precio,entrega,devolucion=CATALOGO[i.indice]
        if not 1<=i.cantidad<=(entrega if c.contexto=="ENTREGA" else devolucion):
            raise HTTPException(422,"Cantidad inválida")
        if i.indice<7 and i.talla.strip().lower() in ("","ninguno"):
            raise HTTPException(422,"Talla obligatoria")
        total+=precio*i.cantidad
    return total
@app.get("/health")
def health():
    return {"status":"ok","mode":"staging","google_configured":all(os.getenv(k) for k in REQUIRED),"writes_enabled":False}
@app.get("/",response_class=HTMLResponse)
def home():
    return "<html lang='es'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Implementos Trade</title><h1>Implementos Trade</h1><p>Entorno de pruebas. Escritura de producción deshabilitada.</p></html>"
@app.get("/api/catalogo",dependencies=[Depends(auth)])
def catalogo():
    return [{"indice":i,"nombre":n,"precio":p,"max_entrega":e,"max_devolucion":d,"talla":i<7} for i,(n,p,e,d) in enumerate(CATALOGO)]
@app.post("/api/calcular",dependencies=[Depends(auth)])
def preview(c:Cargo):
    return {"total":calcular(c),"persistido":False}
@app.get("/api/google/check",dependencies=[Depends(auth)])
def check():
    try:
        s=google("sheets","v4").spreadsheets().get(spreadsheetId=os.environ["GOOGLE_SPREADSHEET_ID"],fields="sheets(properties(title))").execute()
        d=google("drive","v3")
        folders=[d.files().get(fileId=os.environ[k],fields="mimeType,trashed,capabilities(canAddChildren)").execute() for k in REQUIRED[-2:]]
        return {"registro":any(x["properties"]["title"]=="REGISTRO DE CARGOS DIGITALES" for x in s["sheets"]),"folders_ok":all(x["mimeType"]=="application/vnd.google-apps.folder" and not x.get("trashed") and x.get("capabilities",{}).get("canAddChildren") for x in folders)}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(502,"No se pudo verificar Google")
