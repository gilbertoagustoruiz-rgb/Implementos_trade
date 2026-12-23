import json
import logging
import os
import re
import secrets
from fastapi import FastAPI, HTTPException, Depends
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, StrictInt
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from resumen import normalizar, columna_producto, calcular_resumen, encabezados, solicitudes, HOJA_RESUMEN, HOJA_PENDIENTES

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
        raise HTTPException(503,{"mensaje":"Google no configurado","variables_faltantes":[k for k in REQUIRED if not os.getenv(k)]})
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
    if not re.fullmatch(r"[0-9]{8}",c.dni):
        raise HTTPException(422,"El DNI debe tener 8 dígitos; revisa el dato en INFORMACION")
    if c.contexto not in ("ENTREGA","DEVOLUCIÓN"):
        raise HTTPException(422,"Tipo de cargo inválido")
    if not c.items:
        raise HTTPException(422,"Selecciona al menos un implemento")
    seen=set()
    total=0
    for i in c.items:
        if i.indice in seen or not 0<=i.indice<len(CATALOGO):
            raise HTTPException(422,"Implemento inválido o duplicado")
        seen.add(i.indice)
        _,precio,entrega,devolucion=CATALOGO[i.indice]
        if not 1<=i.cantidad<=(entrega if c.contexto=="ENTREGA" else devolucion):
            raise HTTPException(422,"Cantidad inválida")
        if i.indice<7 and i.talla not in tallas(i.indice):
            raise HTTPException(422,"Talla inválida")
        if i.indice>=7 and i.talla:
            raise HTTPException(422,"Este implemento no requiere talla")
        total+=precio*i.cantidad
    return total
@app.get("/health")
def health():
    return {"status":"ok","mode":"produccion" if escritura_habilitada() else "pruebas","google_configured":all(os.getenv(k) for k in REQUIRED),"writes_enabled":escritura_habilitada()}
@app.api_route("/",methods=["GET","HEAD"])
def home():
    return RedirectResponse("/registro",status_code=307)
@app.get("/api/catalogo",dependencies=[Depends(auth)])
def catalogo():
    return [{"indice":i,"nombre":n,"precio":p,"max_entrega":e,"max_devolucion":d,"talla":i<7} for i,(n,p,e,d) in enumerate(CATALOGO)]
@app.post("/api/calcular",dependencies=[Depends(auth)])
def preview(c:Cargo):
    return {"total":calcular(c),"persistido":False}
@app.get("/api/google/check",dependencies=[Depends(auth)])
def check():
    try:
        return verificar_google()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(502,"No se pudo verificar Google")

def verificar_google():
    """Comprobación de solo lectura; no devuelve datos personales."""
    sid=os.environ.get("GOOGLE_SPREADSHEET_ID","")
    sheets=google("sheets","v4").spreadsheets()
    hoja=sheets.get(spreadsheetId=sid,fields="properties(title),sheets(properties(title))").execute()
    tabs={x["properties"]["title"] for x in hoja["sheets"]}
    datos=parse_promotores(sheets.values().get(spreadsheetId=sid,range="'INFORMACION'",valueRenderOption="FORMATTED_VALUE").execute().get("values",[]))
    headers=sheets.values().get(spreadsheetId=sid,range=REGISTRO+"!A1:AD1").execute().get("values",[])
    drive=google("drive","v3")
    folders=[drive.files().get(fileId=os.environ[k],fields="name,mimeType,trashed,capabilities(canAddChildren)").execute() for k in REQUIRED[-2:]]
    return {"hoja":hoja["properties"]["title"],"hoja_id_final":sid[-6:],
        "registro":REGISTRO.strip("'") in tabs,"columnas_ok":encabezado_valido(headers),
        "promotores":len(datos["promotores"]),"dni_invalidos":sum(not re.fullmatch(r"[0-9]{8}",p["dni"]) for p in datos["promotores"]),
        "cadenas_sin_implementos":[x for x in datos["cadenas"] if normalizar(x) not in CANALES],
        "carpetas":[x["name"] for x in folders],
        "folders_ok":all(x["mimeType"]=="application/vnd.google-apps.folder" and not x.get("trashed") and bool(x.get("capabilities",{}).get("canAddChildren")) for x in folders)}


# OAuth setup: administrator only, no token persistence in application logs.
from fastapi import Request
from fastapi.responses import PlainTextResponse, FileResponse
from urllib.parse import urlencode
import httpx
import hashlib
import hmac
import time

REDIRECT_URI = "https://implementos-trade.onrender.com/oauth/google/callback"
SCOPES = "https://www.googleapis.com/auth/drive https://www.googleapis.com/auth/spreadsheets"

@app.get("/registro", dependencies=[Depends(auth)])
def registro():
    return FileResponse("static/registro.html", headers={"Cache-Control":"no-store"})

@app.get("/estilo.css")
def estilo():
    return FileResponse("static/estilo.css", headers={"Cache-Control":"no-cache"})

@app.get("/implementos.js")
def implementos_js():
    return FileResponse("static/implementos.js", headers={"Cache-Control":"no-cache"})

@app.get("/consulta", dependencies=[Depends(auth)])
def consulta():
    return FileResponse("static/consulta.html", headers={"Cache-Control":"no-store"})

@app.get("/oauth/google/start", dependencies=[Depends(auth)])
def oauth_start():
    if os.getenv('GOOGLE_REFRESH_TOKEN') and os.getenv('ENABLE_OAUTH_SETUP')!='true': raise HTTPException(404)
    if not os.getenv("GOOGLE_CLIENT_ID") or not os.getenv("GOOGLE_CLIENT_SECRET"):
        raise HTTPException(503,"Credenciales OAuth pendientes")
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    import base64
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id":os.environ["GOOGLE_CLIENT_ID"],"redirect_uri":REDIRECT_URI,
        "response_type":"code","scope":SCOPES,"access_type":"offline",
        "prompt":"consent","state":state,"code_challenge":challenge,"code_challenge_method":"S256"})
    response = RedirectResponse(url)
    response.set_cookie("oauth_setup",state+"."+verifier,max_age=600,secure=True,httponly=True,samesite="lax",path="/oauth/google/callback")
    response.headers["Cache-Control"]="no-store"
    return response

@app.get("/oauth/google/callback", dependencies=[Depends(auth)])
def oauth_callback(request: Request, code: str = "", state: str = ""):
    if os.getenv("GOOGLE_REFRESH_TOKEN") and os.getenv("ENABLE_OAUTH_SETUP")!="true": raise HTTPException(404)
    cookie = request.cookies.get("oauth_setup","").split(".")
    if len(cookie)!=2 or not code or not state or not secrets.compare_digest(cookie[0].encode(),state.encode()):
        raise HTTPException(400,"Autorización inválida o vencida. Reinicia el proceso.")
    try:
        result = httpx.post("https://oauth2.googleapis.com/token",data={
            "code":code,"client_id":os.environ["GOOGLE_CLIENT_ID"],
            "client_secret":os.environ["GOOGLE_CLIENT_SECRET"],"redirect_uri":REDIRECT_URI,
            "grant_type":"authorization_code","code_verifier":cookie[1]},timeout=20)
        token = result.json().get("refresh_token") if result.is_success else None
    except Exception:
        token = None
    if not token:
        raise HTTPException(502,"Google no devolvió un refresh token. Reinicia la autorización.")
    response = PlainTextResponse("Copia únicamente el valor de la siguiente línea en GOOGLE_REFRESH_TOKEN dentro de Render. No lo compartas.\n\n"+token,headers={"Cache-Control":"no-store, private","Pragma":"no-cache","Referrer-Policy":"no-referrer","X-Content-Type-Options":"nosniff"})
    response.delete_cookie("oauth_setup",path="/oauth/google/callback",secure=True,httponly=True,samesite="lax")
    return response


def normalizar_dni(value):
    """Las celdas numéricas pierden los ceros iniciales; el DNI peruano siempre tiene 8 dígitos."""
    value=str(value).strip()
    return value.lstrip("0").zfill(8) if re.fullmatch(r"[0-9]+",value) and value.strip("0") else value

def parse_promotores(rows):
    if not rows:
        raise ValueError("Hoja vacía")
    headers=[normalizar(x) for x in rows[0]]
    aliases={"coordinador":("COORDINADOR",),"nombre":("PROMOTOR","NOMBRE"),"cadena":("CADENAS","CADENA"),"dni":("DNI","DOCUMENTO")}
    indices={k:next((headers.index(a) for a in names if a in headers),None) for k,names in aliases.items()}
    if any(i is None for i in indices.values()):
        raise ValueError("Columnas requeridas ausentes")
    result=[]
    for row in rows[1:]:
        p={k:str(row[i]).strip() if i<len(row) else "" for k,i in indices.items()}
        p["dni"]=normalizar_dni(p["dni"])
        if p["nombre"]:
            result.append(p)
    return {"promotores":result, "cadenas":sorted({str(row[indices["cadena"]]).strip() for row in rows[1:] if len(row)>indices["cadena"] and str(row[indices["cadena"]]).strip()}),"coordinadores":sorted({p["coordinador"] for p in result if p["coordinador"]})}

@app.get("/api/listas",dependencies=[Depends(auth)])
def listas():
    try:
        rows=google("sheets","v4").spreadsheets().values().get(spreadsheetId=os.environ["GOOGLE_SPREADSHEET_ID"],range="'INFORMACION'",valueRenderOption="FORMATTED_VALUE").execute().get("values",[])
        from fastapi.responses import JSONResponse
        return JSONResponse(parse_promotores(rows),headers={"Cache-Control":"no-store, private"})
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(502,"No se pudo leer INFORMACION")


CANALES={"TOTTUS":"AUTO","FALABELLA":"TXD","RIPLEY":"TXD","PLAZA VEA":"AUTO","OECHSLE":"TXD","CENCOSUD":"AUTO","ESTILOS":"TXD","CONECTA":"AUTO","SODIMAC":"AUTO","HIRAOKA":"TXD"}
PERMITIDOS={"AUTO":{0,1,2,3,8,9,10,11,12},"TXD":{4,5,6,7,8,9}}
MOTIVOS={"Personal Nuevo (Menos de 1 mes de haber ingresado)","Cambio de cadena","Reposición por Pérdida","Devolucion de uniforme","Deteriorado o Desgastado (Uso mayor a 6 meses)","Cese Laboral","Renovación de uniforme","Otro"}
def tallas(i):
    if i in (0,4): return {str(n) for n in range(28,45,2)}
    if i==3: return {str(n) for n in range(36,46)}
    return {"S","M","L","XL","XXL","XXXL"} if i<7 else set()

from pydantic import Field
class CargoCompleto(Cargo):
    coordinador: str = Field(min_length=1,max_length=150)
    nombre: str = Field(min_length=1,max_length=200)
    cadena: str = Field(min_length=1,max_length=100)
    motivo: str = Field(max_length=200)
    observaciones: str = Field(default="",max_length=1000)

def validar_completo(c, datos):
    total=calcular(c)
    canal=CANALES.get(normalizar(c.cadena))
    if not canal or any(i.indice not in PERMITIDOS[canal] for i in c.items):
        raise HTTPException(422,"Implementos no permitidos para la cadena")
    if c.motivo not in MOTIVOS:
        raise HTTPException(422,"Motivo inválido")
    if normalizar(c.cadena) not in {normalizar(x) for x in datos["cadenas"]}:
        raise HTTPException(422,"Cadena no registrada")
    if not any(p["dni"]==c.dni and normalizar(p["nombre"])==normalizar(c.nombre) and normalizar(p["coordinador"])==normalizar(c.coordinador) for p in datos["promotores"]):
        raise HTTPException(422,"Promotor, DNI o coordinador no coinciden")
    return total

@app.post("/api/validar-cargo",dependencies=[Depends(auth)])
def validar_cargo(c:CargoCompleto):
    try:
        rows=google("sheets","v4").spreadsheets().values().get(spreadsheetId=os.environ["GOOGLE_SPREADSHEET_ID"],range="'INFORMACION'",valueRenderOption="FORMATTED_VALUE").execute().get("values",[])
        return {"total":validar_completo(c,parse_promotores(rows)),"persistido":False}
    except HTTPException: raise
    except Exception: raise HTTPException(502,"No se pudo validar contra Google Sheets")


from io import BytesIO
from datetime import datetime
from zoneinfo import ZoneInfo
from fastapi import UploadFile, File, Form
from fastapi.responses import Response
from PIL import Image, ImageChops
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image as PDFImage
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib import colors
from xml.sax.saxutils import escape
from pydantic import ValidationError

# Los celulares guardan muchas fotos JPEG con imágenes adicionales (HDR); Pillow las identifica como MPO.
FORMATOS_FOTO={"JPEG":("jpg","image/jpeg"),"MPO":("jpg","image/jpeg"),"PNG":("png","image/png"),"WEBP":("webp","image/webp")}

def evidencia(raw, firma=False):
    if not raw or len(raw)>8*1024*1024:
        raise HTTPException(422,"Evidencia vacía o mayor a 8 MB")
    try:
        with Image.open(BytesIO(raw)) as im:
            if im.format not in (("PNG",) if firma else FORMATOS_FOTO) or min(im.size)<32:
                raise ValueError()
            if im.width*im.height>16000000:
                raise HTTPException(422,"Imagen mayor a 16 megapíxeles; reduce la resolución de la cámara")
            im.verify()
        with Image.open(BytesIO(raw)) as im:
            rgba=im.convert("RGBA")
            white=Image.new("RGBA",rgba.size,"white")
            white.alpha_composite(rgba)
            rgb=white.convert("RGB")
            if firma:
                ink=rgb.convert("L").point(lambda p:255 if p<160 else 0)
                if ink.histogram()[255]<40 or not ink.getbbox():
                    raise ValueError()
            else:
                if not any(hi-lo>8 for lo,hi in rgb.getextrema()):
                    raise ValueError()
            out=BytesIO()
            rgb.save(out,format="PNG" if firma else "JPEG",quality=90)
            return out.getvalue()
    except HTTPException: raise
    except Exception:
        raise HTTPException(422,"Firma vacía o inválida" if firma else "Fotografía inválida")

def pdf_preliminar(c, firma, definitivo=False, fecha=None, rectificado=None):
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.enums import TA_CENTER
    out=BytesIO()
    doc=SimpleDocTemplate(out,pagesize=(595,842),leftMargin=24,rightMargin=24,topMargin=22,bottomMargin=22)
    body=ParagraphStyle("cargo",fontName="Times-Roman",fontSize=10,leading=12)
    heading=ParagraphStyle("heading",parent=body,fontName="Times-Bold",alignment=TA_CENTER,fontSize=11)
    small=ParagraphStyle("small",parent=body,fontSize=9,leading=10)
    now=fecha or datetime.now(ZoneInfo("America/Lima"))
    mes=("ENERO FEBRERO MARZO ABRIL MAYO JUNIO JULIO AGOSTO SEPTIEMBRE OCTUBRE NOVIEMBRE DICIEMBRE".split())[now.month-1]
    import base64
    logo=PDFImage(BytesIO(base64.b64decode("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")),width=130,height=41.6)
    logo.hAlign="RIGHT"
    story=[logo,Spacer(1,8),Paragraph("<u>CARGO DE "+escape(c.contexto)+" DE IMPLEMENTOS PROMOTORIA PARAISO "+mes+" "+str(now.year)+"</u>",heading)]
    if not definitivo: story.append(Paragraph("VISTA PREVIA - NO REGISTRADO",heading))
    legal=Paragraph("De acuerdo a lo estipulado en la Ley de Seguridad y Salud 29783 ocupacional Titulo V Cap. 1 Art. 60. Los Empleadores proporcionarán a sus empleados Equipos de Protección adecuados, según el tipo de trabajo y riesgo especifico presentes en el desempeño de sus funciones.",small)
    box=Table([[legal]],colWidths=[535]);box.setStyle(TableStyle([("BOX",(0,0),(-1,-1),0.6,colors.black)]))
    story.extend([Spacer(1,6),box,Spacer(1,8),Paragraph("Yo <b>"+escape(c.nombre)+"</b>, identificado con DNI N° <b>"+escape(c.dni)+"</b>. Confirmo "+("la entrega" if c.contexto=="ENTREGA" else "la devolución")+" de los implementos asignados para la realización de mis funciones como promotor de ventas en la cadena <b>"+escape(c.cadena)+"</b>.",body),Spacer(1,8)])
    names=["Pantalón Drill","Polo Rojo Pique manga corta 100% algodón reactivo con logo bordado","Casaca - Tela Piel de Tiburón Sofshell con logo bordado","Zapato Punta de Acero (Botas de Seguridad)","Pantalón de vestir","Blusa o camisa con logo","Saco de Vestir","Corbata (caballero)","Folder rojo Paraiso","Fotocheck con Lanyard Below","Casco blanco con barbiquejo","Guantes de seguridad","Arnés"]
    items={i.indice:i for i in c.items}
    rows=[["Precio Unt","Detalle de Prenda","Talla","Cantidad"]]
    for n,name in enumerate(names):
        i=items.get(n)
        rows.append([f"{CATALOGO[n][1]:.2f}",Paragraph(escape(name),small),i.talla if i and n<7 else ("-" if n>=7 else ""),str(i.cantidad) if i else ""])
    t=Table(rows,colWidths=[55,305,75,100],repeatRows=1)
    t.setStyle(TableStyle([("FONTNAME",(0,0),(-1,-1),"Times-Roman"),("FONTNAME",(0,0),(-1,0),"Times-Bold"),("FONTSIZE",(0,0),(-1,-1),9),("GRID",(0,0),(-1,-1),0.4,colors.grey),("ALIGN",(0,0),(0,-1),"CENTER"),("ALIGN",(2,0),(-1,-1),"CENTER"),("VALIGN",(0,0),(-1,-1),"MIDDLE"),("BACKGROUND",(2,8),(2,-1),colors.HexColor("#dddddd")),("TOPPADDING",(0,0),(-1,-1),4),("BOTTOMPADDING",(0,0),(-1,-1),4)]))
    story.extend([t,Spacer(1,10),Paragraph("<b>FECHA DE "+escape(c.contexto)+":</b> "+now.strftime("%d/%m/%Y"),body),Spacer(1,8),Paragraph("Los implementos detallados en el presente documento han sido entregados en calidad de préstamo, siendo de mi exclusiva responsabilidad su correcto uso, cuidado y conservación. Asimismo, me comprometo a utilizarlos correctamente y no destinarlos a fines distintos a los establecidos por la empresa.<br/>En caso de pérdida, robo, daño, deterioro por mal uso o no devolución al término de la relación laboral, autorizo el descuento correspondiente según los precios establecidos por la empresa.",small),Spacer(1,8)])
    with Image.open(BytesIO(firma)) as im: w,h=im.size
    scale=min(220/w,48/h)
    signature=Table([[Paragraph("<b>FIRMA:</b>",body),PDFImage(BytesIO(firma),width=w*scale,height=h*scale)]],colWidths=[55,480])
    signature.setStyle(TableStyle([("VALIGN",(0,0),(-1,-1),"MIDDLE"),("ALIGN",(1,0),(1,0),"LEFT")]))
    story.extend([signature,Paragraph("<b>NOMBRE:</b> "+escape(c.nombre),body),Paragraph("<b>DNI:</b> "+escape(c.dni),body),Spacer(1,8)])
    # Una fila por línea, para que un texto largo pueda continuar en otra página.
    lineas=[escape(c.motivo)]+[escape(x) for x in c.observaciones.splitlines() if x.strip()]
    obs=Table([[Paragraph("OBSERVACIONES",body)]]+[[Paragraph(x,body)] for x in lineas],colWidths=[535])
    obs.setStyle(TableStyle([("BOX",(0,0),(-1,-1),0.5,colors.black),("LINEBELOW",(0,0),(-1,0),0.5,colors.black),("TOPPADDING",(0,1),(-1,-1),1),("BOTTOMPADDING",(0,1),(-1,-2),1)]))
    story.extend([obs,Spacer(1,6),Paragraph("Doña Rosaura 164, Surco · www.belowgroup.com.pe",heading)])
    if rectificado: story.append(Paragraph("DOCUMENTO RECTIFICADO EL "+rectificado.strftime("%d/%m/%Y %H:%M")+". Firma correspondiente al cargo original; no acredita aceptación de la rectificación.",small))
    doc.build(story)
    return out.getvalue()

@app.post("/api/pdf-prueba",dependencies=[Depends(auth)])
def pdf_prueba(cargo: str=Form(...), foto: UploadFile=File(...), firma: UploadFile=File(...)):
    try:
        c=CargoCompleto.model_validate_json(cargo)
    except ValidationError:
        raise HTTPException(422,"Datos del cargo inválidos")
    evidencia(foto.file.read(8*1024*1024+1))
    sig=evidencia(firma.file.read(8*1024*1024+1),True)
    try:
        rows=google("sheets","v4").spreadsheets().values().get(spreadsheetId=os.environ["GOOGLE_SPREADSHEET_ID"],range="'INFORMACION'",valueRenderOption="FORMATTED_VALUE").execute().get("values",[])
        validar_completo(c,parse_promotores(rows))
        return Response(pdf_preliminar(c,sig),media_type="application/pdf",headers={"Cache-Control":"no-store","Content-Disposition":"attachment; filename=cargo-prueba.pdf"})
    except HTTPException: raise
    except Exception: raise HTTPException(502,"No se pudo generar la vista previa")


# Persistence primitives. Production writes remain gated until integration tests.
from googleapiclient.http import MediaIoBaseUpload
from uuid import UUID
from threading import Lock
registro_lock=Lock()
REGISTRO="'REGISTRO DE CARGOS DIGITALES'"
HISTORIAL="'HISTORIAL DE MODIFICACIONES'"
def fecha_hoja(fecha):
    """Número de serie de Google Sheets, en hora local."""
    return (fecha.replace(tzinfo=None)-datetime(1899,12,30)).total_seconds()/86400

def encabezado_registro():
    esperado=["FECHA Y HORA","TIPO DE CARGO","NOMBRE COMPLETO","COORDINADOR","DNI","CADENA"]
    for n,(nombre,*_) in enumerate(CATALOGO):
        esperado+=[nombre]+(["TALLA - "+nombre] if n<7 else [])
    return [normalizar(x) for x in esperado+["MOTIVO","ENLACE PDF","TOTAL MONTO","FOTO DEL PROMOTOR"]]

def encabezado_valido(headers):
    return bool(headers) and [normalizar(x) for x in headers[0]]==encabezado_registro()

def nombre_archivo(*partes):
    """Mismo formato de nombres que la app anterior: CARGO_ENTREGA_NOMBRE_COMPLETO_DNI."""
    return "_".join(re.sub(r"\s+","_",re.sub(r'[\\/:*?"<>|]',"",p).strip()) for p in partes)

def fila_cargo(c, fecha, pdf_url, foto_url):
    # Mismos tipos que las filas existentes (fecha, DNI y tallas numéricos, vacío si no
    # se entregó), porque las pestañas de resumen y pendientes se calculan a partir de ellas.
    row=[fecha,c.contexto,c.nombre,c.coordinador,int(c.dni),c.cadena]
    items={i.indice:i for i in c.items}
    for n in range(13):
        i=items.get(n)
        row.append(i.cantidad if i else "")
        if n<7: row.append((int(i.talla) if i.talla.isdigit() else i.talla) if i else "")
    return row+[c.motivo,pdf_url,calcular(c),foto_url]

def formato_fila(hoja, sid, fila):
    """Formato de fecha y moneda de la fila nueva. La fila ya está guardada: un fallo aquí no invalida el registro."""
    try:
        gid=next(x["properties"]["sheetId"] for x in hoja.get(spreadsheetId=sid,fields="sheets(properties(sheetId,title))").execute()["sheets"] if x["properties"]["title"]==REGISTRO.strip("'"))
        formatos=[(0,"DATE_TIME","dd/MM/yyyy HH:mm"),(28,"NUMBER",'"S/ "#,##0.00')]
        hoja.batchUpdate(spreadsheetId=sid,body={"requests":[{"repeatCell":{
            "range":{"sheetId":gid,"startRowIndex":fila-1,"endRowIndex":fila,"startColumnIndex":col,"endColumnIndex":col+1},
            "cell":{"userEnteredFormat":{"numberFormat":{"type":tipo,"pattern":patron}}},
            "fields":"userEnteredFormat.numberFormat"}} for col,tipo,patron in formatos]}).execute()
    except Exception as e:
        logging.warning("Fila %s guardada sin formato: %s",fila,type(e).__name__)

def subir_evidencia(drive, folder, nombre, raw, mime, cargo_id, tipo, descripcion=None, **propiedades):
    return drive.files().create(body={**({"description":descripcion} if descripcion else {}),"name":nombre,"parents":[folder],"appProperties":{"cargo_id":cargo_id,"tipo":tipo,**propiedades}},media_body=MediaIoBaseUpload(BytesIO(raw),mimetype=mime,resumable=False),fields="id,webViewLink").execute()

def archivos_cargo(drive, cargo_id):
    """Archivos subidos por intentos anteriores del mismo cargo, incluidos los de la papelera."""
    files=[]
    token=None
    while True:
        result=drive.files().list(q=f"appProperties has {{ key='cargo_id' and value='{cargo_id}' }}",fields="files(id,webViewLink,trashed,appProperties),nextPageToken",pageToken=token).execute()
        files+=result.get("files",[])
        token=result.get("nextPageToken")
        if not token: return files

def huella_cargo(c, foto, firma):
    h=hashlib.sha256()
    for parte in (c.model_dump_json().encode(),foto,firma):
        h.update(hashlib.sha256(parte).digest())
    return h.hexdigest()

def enlace(archivo):
    return archivo.get("webViewLink") or "https://drive.google.com/open?id="+archivo["id"]

def subcarpeta(drive, parent, nombre):
    result=drive.files().list(q=f"'{parent}' in parents and name = '{nombre}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false",fields="files(id),nextPageToken",pageSize=100).execute()
    files=result.get("files",[])
    if len(files)>1 or result.get("nextPageToken"): raise HTTPException(409,"Hay más de una carpeta "+nombre)
    if files: return files[0]["id"]
    return drive.files().create(body={"name":nombre,"mimeType":"application/vnd.google-apps.folder","parents":[parent]},fields="id").execute()["id"]

def carpeta_firmas(drive):
    return subcarpeta(drive,os.environ["GOOGLE_PHOTOS_FOLDER_ID"],"FIRMAS DIGITALES")

def carpeta_respaldos(drive):
    """La misma carpeta que usa la app anterior, junto a la de PDF."""
    parents=drive.files().get(fileId=os.environ["GOOGLE_PDF_FOLDER_ID"],fields="parents").execute().get("parents")
    if not parents: raise HTTPException(409,"No se encontró la carpeta principal de los cargos")
    return subcarpeta(drive,parents[0],"RESPALDOS CARGOS - RESTRINGIDO")

def leer_registro(sheets, sid, **opciones):
    return sheets.get(spreadsheetId=sid,range=REGISTRO+"!A2:AD",**opciones).execute().get("values",[])

def actualizar_resumen(hoja, sid):
    """Recalcula RESUMEN y PENDIENTES. El cargo ya está guardado: un fallo se registra y se corrige en la siguiente actualización."""
    try:
        meta=hoja.get(spreadsheetId=sid,fields="sheets(properties(sheetId,title,gridProperties(rowCount)))").execute()["sheets"]
        propiedades={x["properties"]["title"]:x["properties"] for x in meta}
        for titulo,esperado in encabezados(CATALOGO).items():
            actual=hoja.values().get(spreadsheetId=sid,range=f"'{titulo}'!A2:AH2").execute().get("values",[[]])[0]
            if [normalizar(x) for x in actual]!=[normalizar(x) for x in esperado]: raise ValueError("Encabezados distintos en "+titulo)
        resumen,pendientes=calcular_resumen(leer_registro(hoja.values(),sid,valueRenderOption="UNFORMATTED_VALUE"),CATALOGO)
        hoja.batchUpdate(spreadsheetId=sid,body={"requests":solicitudes(HOJA_RESUMEN,propiedades[HOJA_RESUMEN],resumen)+solicitudes(HOJA_PENDIENTES,propiedades[HOJA_PENDIENTES],pendientes)}).execute()
        return True
    except Exception as e:
        logging.error("Resumen no actualizado: %s %s",type(e).__name__,e if isinstance(e,ValueError) else "")
        return False

def comparar_resumen():
    """Diferencias entre lo que calcularía esta app y lo que hay en las pestañas; solo lectura y sin datos personales."""
    sid=os.environ["GOOGLE_SPREADSHEET_ID"]
    sheets=google("sheets","v4").spreadsheets().values()
    calculado=calcular_resumen(leer_registro(sheets,sid,valueRenderOption="UNFORMATTED_VALUE"),CATALOGO)
    salida={}
    for titulo,filas in zip((HOJA_RESUMEN,HOJA_PENDIENTES),calculado):
        actuales=sheets.get(spreadsheetId=sid,range=f"'{titulo}'!A3:AH",valueRenderOption="UNFORMATTED_VALUE").execute().get("values",[])
        clave=lambda f:tuple(str(round(x,4) if isinstance(x,float) else x).strip().removesuffix(".0") for x in f)
        a,b={clave(f) for f in filas},{clave(f) for f in actuales}
        salida[titulo]={"calculadas":len(filas),"actuales":len(actuales),"solo_calculadas":len(a-b),"solo_actuales":len(b-a)}
    return salida

@app.get("/api/cargos",dependencies=[Depends(auth)])
def consultar_cargos(dni: str, limit: int=50):
    if not re.fullmatch(r"[0-9]{8}",dni) or not 1<=limit<=100: raise HTTPException(422,"Filtro inválido")
    try:
        sid=os.environ["GOOGLE_SPREADSHEET_ID"]
        sheets=google("sheets","v4").spreadsheets().values()
        rows=leer_registro(sheets,sid,valueRenderOption="FORMATTED_VALUE")
        propios=pdfs_propios(dni)
        result=[]
        nombres=set()
        for idx,row in reversed(list(enumerate(rows,2))):
            if len(row)<5 or normalizar_dni(row[4])!=dni: continue
            row=row+[""]*max(0,30-len(row))
            nombres.add(normalizar(row[2]))
            if len(result)>=limit: continue
            items=[]
            for n,(nombre,*_) in enumerate(CATALOGO):
                col=columna_producto(n)
                if str(row[col]).strip() not in ("","0"):
                    items.append({"indice":n,"nombre":nombre,"cantidad":row[col],"talla":row[col+1] if n<7 else ""})
            pdf_id=id_archivo(row[27])
            result.append({"fila":idx,"fecha":row[0],"tipo":row[1],"nombre":row[2],"coordinador":row[3],"dni":dni,"items":items,"cadena":row[5],"motivo":row[26],"pdf":row[27],"total":row[28],"foto":row[29],"rectificable":pdf_id if pdf_id in propios else ""})
        _,saldos=calcular_resumen(rows,CATALOGO)
        pendientes=[{"nombre":CATALOGO[n][0],"cantidad":f[5+2*n]} for f in saldos if normalizar(f[2]) in nombres for n in range(13) if f[5+2*n]]
        from fastapi.responses import JSONResponse
        return JSONResponse({"cargos":result,"pendientes":pendientes},headers={"Cache-Control":"no-store, private"})
    except HTTPException: raise
    except Exception: raise HTTPException(502,"No se pudo consultar el registro")


def id_archivo(url):
    m=re.search(r"/d/([\w-]+)|[?&]id=([\w-]+)",str(url))
    return (m[1] or m[2]) if m else ""

def pdfs_propios(dni):
    """PDF generados por esta app. Los de la app anterior se rectifican desde la hoja, con su menú Cargo Digital."""
    try:
        files=google("drive","v3").files().list(q=f"appProperties has {{ key='dni' and value='{dni}' }} and trashed = false",fields="files(id)",pageSize=100).execute().get("files",[])
        return {f["id"] for f in files}
    except Exception as e:
        logging.warning("Consulta sin rectificación: %s",type(e).__name__)
        return set()

def escritura_habilitada():
    return os.getenv("ENABLE_CARGO_WRITES","").lower()=="true"

@app.post("/api/cargos",dependencies=[Depends(auth)])
def registrar_cargo(cargo: str=Form(...), cargo_id: str=Form(...), foto: UploadFile=File(...), firma: UploadFile=File(...)):
    if not escritura_habilitada():
        raise HTTPException(503,"Registro definitivo deshabilitado durante pruebas")
    try:
        uid=str(UUID(cargo_id))
        c=CargoCompleto.model_validate_json(cargo)
    except (ValueError,ValidationError):
        raise HTTPException(422,"Identificador o cargo inválido")
    rawfoto=foto.file.read(8*1024*1024+1)
    rawfirma=firma.file.read(8*1024*1024+1)
    evidencia(rawfoto)
    sig=evidencia(rawfirma,True)
    with registro_lock:
        try:
            hoja=google("sheets","v4").spreadsheets()
            sheets=hoja.values()
            sid=os.environ["GOOGLE_SPREADSHEET_ID"]
            rows=sheets.get(spreadsheetId=sid,range="'INFORMACION'").execute().get("values",[])
            validar_completo(c,parse_promotores(rows))
            headers=sheets.get(spreadsheetId=sid,range=REGISTRO+"!A1:AD1").execute().get("values",[])
            if not encabezado_valido(headers):
                raise HTTPException(409,"Estructura del registro incompatible")
            drive=google("drive","v3")
            huella=huella_cargo(c,rawfoto,rawfirma)
            previos=archivos_cargo(drive,uid)
            pdfs=[f for f in previos if f["appProperties"].get("tipo")=="pdf"]
            if pdfs:
                # Un intento anterior pudo escribir la fila aunque la respuesta se perdiera.
                enlaces=sheets.get(spreadsheetId=sid,range=REGISTRO+"!AB2:AB",valueRenderOption="FORMATTED_VALUE").execute().get("values",[])
                for fila,celda in enumerate(enlaces,2):
                    registrado=next((f for f in pdfs if celda and f["id"] in str(celda[0])),None)
                    if not registrado: continue
                    if registrado["appProperties"].get("huella")!=huella:
                        raise HTTPException(409,"Este cargo ya fue registrado con otros datos. Recarga la página para registrar uno nuevo")
                    return {"persistido":True,"resumen":actualizar_resumen(hoja,sid),"cargo_id":uid,"pdf":enlace(registrado),"total":calcular(c),"rango":f"{REGISTRO}!A{fila}:AD{fila}"}
            # Reutilizar solo evidencias de un intento con exactamente los mismos datos.
            reutilizables={f["appProperties"].get("tipo"):f for f in previos if not f.get("trashed") and f["appProperties"].get("huella")==huella}
            # Store original bytes, not recompressed evidence.
            with Image.open(BytesIO(rawfoto)) as im:
                ext,mime=FORMATOS_FOTO[im.format]
            ahora=datetime.now(ZoneInfo("America/Lima"))
            if "pdf" in reutilizables:
                # La fila debe llevar la misma fecha que el PDF ya generado.
                ahora=datetime.fromisoformat(reutilizables["pdf"]["appProperties"]["fecha"])
            photo=reutilizables.get("foto") or subir_evidencia(drive,os.environ["GOOGLE_PHOTOS_FOLDER_ID"],nombre_archivo(c.nombre,c.dni)+"."+ext,rawfoto,mime,uid,"foto",huella=huella)
            if "firma" not in reutilizables:
                subir_evidencia(drive,carpeta_firmas(drive),nombre_archivo("FIRMA",c.nombre,c.dni)+".png",rawfirma,"image/png",uid,"firma",descripcion=c.model_dump_json(),huella=huella)
            document=reutilizables.get("pdf") or subir_evidencia(drive,os.environ["GOOGLE_PDF_FOLDER_ID"],nombre_archivo("CARGO",normalizar(c.contexto),c.nombre,c.dni)+".pdf",pdf_preliminar(c,sig,definitivo=True,fecha=ahora),"application/pdf",uid,"pdf",huella=huella,fecha=ahora.isoformat(),dni=c.dni)
            row=fila_cargo(c,fecha_hoja(ahora),enlace(document),enlace(photo))
            result=sheets.append(spreadsheetId=sid,range=REGISTRO+"!A:AD",valueInputOption="RAW",insertDataOption="INSERT_ROWS",body={"values":[row]}).execute()
            fila=re.search(r"![A-Z]+([0-9]+)",result.get("updates",{}).get("updatedRange",""))
            if fila: formato_fila(hoja,sid,int(fila[1]))
            return {"persistido":True,"resumen":actualizar_resumen(hoja,sid),"cargo_id":uid,"pdf":enlace(document),"total":calcular(c),"rango":result.get("updates",{}).get("updatedRange")}
        except HTTPException: raise
        except Exception as e:
            # Preserve potentially committed files after ambiguous network failures.
            logging.error("Registro %s no confirmado: %s",uid,type(e).__name__)
            raise HTTPException(502,"Registro no confirmado. Vuelve a pulsar Registrar para reintentar sin duplicarlo. Identificador: "+uid)


class Rectificacion(BaseModel):
    pdf_id: str = Field(pattern=r"^[\w-]{1,100}$")
    responsable: str = Field(min_length=3,max_length=100)
    items: list[Item]

@app.post("/api/cargos/rectificar",dependencies=[Depends(auth)])
def rectificar_cargo(r: Rectificacion):
    """Corrige tallas y cantidades: guarda la versión anterior del PDF, anota el cambio y conserva la firma original."""
    if not escritura_habilitada():
        raise HTTPException(503,"Registro definitivo deshabilitado durante pruebas")
    if not r.responsable.strip(): raise HTTPException(422,"Indica quién hace la corrección")
    with registro_lock:
        try:
            sid=os.environ["GOOGLE_SPREADSHEET_ID"]
            hoja=google("sheets","v4").spreadsheets()
            sheets=hoja.values()
            if not encabezado_valido(sheets.get(spreadsheetId=sid,range=REGISTRO+"!A1:AD1").execute().get("values",[])):
                raise HTTPException(409,"Estructura del registro incompatible")
            filas=[(n,f) for n,f in enumerate(leer_registro(sheets,sid,valueRenderOption="UNFORMATTED_VALUE"),2) if len(f)>27 and id_archivo(f[27])==r.pdf_id]
            if len(filas)!=1: raise HTTPException(409,"No se encontró una única fila con ese PDF en el registro")
            numero_fila,fila=filas[0]
            drive=google("drive","v3")
            pdf=drive.files().get(fileId=r.pdf_id,fields="id,name,appProperties").execute()
            propiedades=pdf.get("appProperties",{})
            firma=next((f for f in archivos_cargo(drive,propiedades["cargo_id"]) if f["appProperties"].get("tipo")=="firma" and f["appProperties"].get("huella")==propiedades.get("huella") and not f.get("trashed")),None) if propiedades.get("cargo_id") else None
            if not firma: raise HTTPException(409,"Este cargo se corrige desde la hoja, con el menú Cargo Digital")
            original=CargoCompleto.model_validate_json(drive.files().get(fileId=firma["id"],fields="description").execute()["description"])
            nuevo=original.model_copy(update={"items":r.items})
            total=calcular(nuevo)
            if any(i.indice not in PERMITIDOS[CANALES[normalizar(nuevo.cadena)]] for i in nuevo.items):
                raise HTTPException(422,"Implementos no permitidos para la cadena")
            corregida=fila_cargo(nuevo,fila[0],fila[27],"")[6:26]
            anterior=(fila+[""]*30)[6:26]
            titulos=encabezado_registro()[6:26]
            texto=lambda v:"" if v in ("",0,None) else str(v)
            cambios=[[titulos[n],anterior[n],corregida[n]] for n in range(20) if texto(anterior[n])!=texto(corregida[n])]
            if not cambios: raise HTTPException(422,"No hay cambios que guardar")
            ahora=datetime.now(ZoneInfo("America/Lima"))
            documento=pdf_preliminar(nuevo,evidencia(drive.files().get_media(fileId=firma["id"]).execute(),True),definitivo=True,fecha=datetime.fromisoformat(propiedades["fecha"]),rectificado=ahora)
            drive.files().copy(fileId=r.pdf_id,body={"name":f"VERSION_{r.pdf_id}_{ahora:%Y%m%d_%H%M%S}.pdf","parents":[carpeta_respaldos(drive)],"appProperties":{"tipo":"version","dni":"-"}},fields="id").execute()
            historial=sheets.append(spreadsheetId=sid,range=HISTORIAL+"!A:F",valueInputOption="RAW",insertDataOption="INSERT_ROWS",body={"values":[[fecha_hoja(ahora),r.responsable.strip()+" (app Render)",r.pdf_id,numero_fila,json.dumps(cambios,ensure_ascii=False),"EN PROCESO"]]}).execute()
            drive.files().update(fileId=r.pdf_id,media_body=MediaIoBaseUpload(BytesIO(documento),mimetype="application/pdf",resumable=False),fields="id").execute()
            sheets.batchUpdate(spreadsheetId=sid,body={"valueInputOption":"RAW","data":[{"range":f"{REGISTRO}!G{numero_fila}:Z{numero_fila}","values":[corregida]},{"range":f"{REGISTRO}!AC{numero_fila}","values":[[total]]}]}).execute()
            marcar_historial(hoja,sid,historial)
            return {"rectificado":True,"resumen":actualizar_resumen(hoja,sid),"total":total,"cambios":len(cambios)}
        except HTTPException: raise
        except Exception as e:
            logging.error("Rectificación de %s no confirmada: %s",r.pdf_id,type(e).__name__)
            raise HTTPException(502,"Corrección no confirmada. Vuelve a intentarlo")

def marcar_historial(hoja, sid, respuesta):
    """La corrección ya está aplicada: un fallo al anotar el estado no la invalida."""
    try:
        fila=int(re.search(r"![A-Z]+([0-9]+)",respuesta["updates"]["updatedRange"])[1])
        hoja.values().update(spreadsheetId=sid,range=f"{HISTORIAL}!F{fila}",valueInputOption="RAW",body={"values":[["APLICADO"]]}).execute()
        gid=next(x["properties"]["sheetId"] for x in hoja.get(spreadsheetId=sid,fields="sheets(properties(sheetId,title))").execute()["sheets"] if x["properties"]["title"]==HISTORIAL.strip("'"))
        hoja.batchUpdate(spreadsheetId=sid,body={"requests":[{"repeatCell":{"range":{"sheetId":gid,"startRowIndex":fila-1,"endRowIndex":fila,"startColumnIndex":0,"endColumnIndex":1},"cell":{"userEnteredFormat":{"numberFormat":{"type":"DATE_TIME","pattern":"dd/MM/yyyy HH:mm"}}},"fields":"userEnteredFormat.numberFormat"}}]}).execute()
    except Exception as e:
        logging.warning("Historial sin marcar: %s",type(e).__name__)


@app.on_event("startup")
def storage_smoke_test():
    if os.getenv("RUN_STORAGE_SMOKE_TEST")!="true": return
    from uuid import uuid4
    from PIL import ImageDraw
    uid=str(uuid4())
    drive=google("drive","v3")
    sheets=google("sheets","v4").spreadsheets()
    sid=os.environ["GOOGLE_SPREADSHEET_ID"]
    ids=[]
    tab=None
    try:
        c=CargoCompleto(dni="00000000",contexto="ENTREGA",coordinador="PRUEBA TECNICA",nombre="PRUEBA TECNICA",cadena="TOTTUS",motivo="Otro",items=[{"indice":0,"cantidad":1,"talla":"34"}])
        im=Image.new("RGB",(320,160),"white")
        ImageDraw.Draw(im).line([(20,80),(90,20),(160,100),(290,40)],fill="black",width=5)
        buf=BytesIO();im.save(buf,format="PNG");raw=buf.getvalue()
        sig=evidencia(raw,True);evidencia(raw)
        pdf=pdf_preliminar(c,sig,definitivo=True)
        links=[]
        for folder,kind,data,mime in [(os.environ["GOOGLE_PHOTOS_FOLDER_ID"],"foto",raw,"image/png"),(carpeta_firmas(drive),"firma",raw,"image/png"),(os.environ["GOOGLE_PDF_FOLDER_ID"],"pdf",pdf,"application/pdf")]:
            file=subir_evidencia(drive,folder,"PRUEBA_TECNICA_"+uid+"_"+kind,data,mime,uid,kind)
            ids.append(file["id"])
            if drive.files().get_media(fileId=file["id"]).execute()!=data: raise RuntimeError("Contenido no coincide")
            links.append("https://drive.google.com/open?id="+file["id"])
        title="PRUEBA_TECNICA_"+uid[:8]
        tab=sheets.batchUpdate(spreadsheetId=sid,body={"requests":[{"addSheet":{"properties":{"title":title,"gridProperties":{"rowCount":5,"columnCount":30}}}}]}).execute()["replies"][0]["addSheet"]["properties"]["sheetId"]
        row=fila_cargo(c,fecha_hoja(datetime.now(ZoneInfo("America/Lima")).replace(microsecond=0)),links[2],links[0])
        sheets.values().append(spreadsheetId=sid,range=title+"!A1:AD",valueInputOption="RAW",body={"values":[row]}).execute()
        actual=sheets.values().get(spreadsheetId=sid,range=title+"!A1:AD1",valueRenderOption="UNFORMATTED_VALUE").execute()["values"][0]
        # La fecha es decimal y puede variar en el último dígito.
        if actual[1:]!=row[1:] or abs(actual[0]-row[0])>1e-6: raise RuntimeError("Registro no coincide")
        # Lo mismo que hacen el resumen y la rectificación, sobre la pestaña y el PDF temporales.
        _,saldos=calcular_resumen(leer_registro(sheets.values(),sid,valueRenderOption="UNFORMATTED_VALUE"),CATALOGO)
        sheets.batchUpdate(spreadsheetId=sid,body={"requests":[{"updateSheetProperties":{"properties":{"sheetId":tab,"gridProperties":{"rowCount":5,"columnCount":34}},"fields":"gridProperties(rowCount,columnCount)"}}]+solicitudes(HOJA_PENDIENTES,{"sheetId":tab,"gridProperties":{"rowCount":5}},saldos)}).execute()
        escritos=sheets.values().get(spreadsheetId=sid,range=title+"!A3:AH",valueRenderOption="UNFORMATTED_VALUE").execute().get("values",[])
        if len(escritos)!=max(1,len(saldos)) or (saldos and escritos[-1][1:]!=saldos[-1][1:]): raise RuntimeError("Resumen no coincide")
        copia=drive.files().copy(fileId=ids[2],body={"name":"PRUEBA_TECNICA_"+uid+"_version","parents":[carpeta_respaldos(drive)],"appProperties":{"tipo":"version","dni":"-"}},fields="id").execute()
        ids.append(copia["id"])
        otro=pdf_preliminar(c,sig,definitivo=True,rectificado=datetime.now(ZoneInfo("America/Lima")))
        drive.files().update(fileId=ids[2],media_body=MediaIoBaseUpload(BytesIO(otro),mimetype="application/pdf",resumable=False),fields="id").execute()
        if drive.files().get_media(fileId=ids[2]).execute()!=otro or drive.files().get_media(fileId=copia["id"]).execute()!=pdf: raise RuntimeError("Rectificación no coincide")
        logging.warning("STORAGE_SMOKE_OK: PDF, foto, firma, 30 columnas, resumen y rectificación verificados")
    finally:
        try:
            if tab is not None: sheets.batchUpdate(spreadsheetId=sid,body={"requests":[{"deleteSheet":{"sheetId":tab}}]}).execute()
        finally:
            for fid in ids: drive.files().update(fileId=fid,body={"trashed":True}).execute()


@app.on_event("startup")
def diagnostico_google():
    """Deja en los registros de Render si la conexión con Google está completa, sin escribir nada."""
    if not all(os.getenv(k) for k in REQUIRED): return
    from threading import Thread
    from google.auth.exceptions import RefreshError
    def revisar():
        try:
            logging.warning("GOOGLE_CHECK %s",verificar_google())
            logging.warning("RESUMEN_CHECK %s",comparar_resumen())
        except RefreshError as e:
            logging.error("GOOGLE_CHECK_ERROR autorización de Google vencida o revocada: %s",e.args[0] if e.args else "")
        except Exception as e:
            logging.error("GOOGLE_CHECK_ERROR %s %s",type(e).__name__,getattr(e,"status_code","") or getattr(getattr(e,"resp",None),"status",""))
    Thread(target=revisar,daemon=True).start()
