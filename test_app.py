from fastapi.testclient import TestClient
from app import app
import pytest
# Render ejecuta las pruebas al construir con las variables reales del servicio; no deben influir en ellas.
@pytest.fixture(autouse=True)
def entorno_limpio(monkeypatch):
    from app import REQUIRED
    for k in REQUIRED+("APP_SECRET_KEY","ENABLE_CARGO_WRITES","ENABLE_OAUTH_SETUP","RUN_STORAGE_SMOKE_TEST"):
        monkeypatch.delenv(k,raising=False)
@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("APP_SECRET_KEY","test-only")
    return TestClient(app)
def test_health(client):
    assert client.get("/health").json()["writes_enabled"] is False
def test_auth(client):
    assert client.get("/api/catalogo").status_code==401
def test_catalog(client):
    assert len(client.get("/api/catalogo",auth=("admin","test-only")).json())==13
@pytest.mark.parametrize("items,code,total",[
([{"indice":10,"cantidad":1}],200,17),
([{"indice":11,"cantidad":3},{"indice":12,"cantidad":1}],200,131),
([{"indice":0,"cantidad":2,"talla":"34"}],200,84),
([{"indice":0,"cantidad":3,"talla":"34"}],422,None),
([{"indice":0,"cantidad":1}],422,None),
([{"indice":10,"cantidad":1},{"indice":10,"cantidad":1}],422,None)])
def test_calculo(client,items,code,total):
    r=client.post("/api/calcular",auth=("admin","test-only"),json={"dni":"01234567","contexto":"ENTREGA","items":items})
    assert r.status_code==code
    if total is not None: assert r.json()["total"]==total


def test_parse_lists():
    from app import parse_promotores
    result=parse_promotores([[" COORDINADOR ","Nombre","CADENAS","DOCUMENTO"],["C","P","T","01234567"],["C","Q","T","12345678"],["C","","T",""]])
    assert result["coordinadores"]==["C"]
    assert result["cadenas"]==["T"]
    assert len(result["promotores"])==2
    assert result["promotores"][0]["dni"]=="01234567"

def test_lists_protected(client):
    assert client.get("/api/listas").status_code==401

def test_missing_headers():
    from app import parse_promotores
    with pytest.raises(ValueError):
        parse_promotores([["NOMBRE"]])


@pytest.mark.parametrize("changes", [{"cadena":"RIPLEY"},{"motivo":"Inventado"},{"dni":"99999999"},{"coordinador":"Otro"},{"items":[{"indice":0,"cantidad":1,"talla":"99"}]}])
def test_full_reject(changes):
    from app import CargoCompleto, validar_completo
    from fastapi import HTTPException
    payload=dict(dni="01234567",contexto="ENTREGA",coordinador="C",nombre="P",cadena="TOTTUS",motivo="Otro",items=[{"indice":0,"cantidad":1,"talla":"34"}])
    datos={"cadenas":["TOTTUS","RIPLEY"],"promotores":[{"dni":"01234567","nombre":"P","coordinador":"C"}]}
    assert validar_completo(CargoCompleto(**payload),datos)==42
    payload.update(changes)
    with pytest.raises(HTTPException):
        validar_completo(CargoCompleto(**payload),datos)


def test_evidence_and_pdf():
    from app import evidencia,pdf_preliminar,CargoCompleto
    from PIL import Image,ImageDraw
    from io import BytesIO
    from fastapi import HTTPException
    im=Image.new("RGB",(300,100),"white")
    b=BytesIO();im.save(b,format="PNG")
    with pytest.raises(HTTPException): evidencia(b.getvalue(),True)
    with pytest.raises(HTTPException): evidencia(b"invalid")
    ImageDraw.Draw(im).line([(10,10),(80,80),(180,20)],fill="black",width=4)
    b=BytesIO();im.save(b,format="PNG")
    sig=evidencia(b.getvalue(),True)
    c=CargoCompleto(dni="01234567",contexto="ENTREGA",coordinador="C",nombre="P",cadena="TOTTUS",motivo="Otro",items=[{"indice":0,"cantidad":1,"talla":"34"}])
    assert pdf_preliminar(c,sig).startswith(b"%PDF-")

def test_pdf_requires_auth(client):
    assert client.post("/api/pdf-prueba").status_code==401


def test_sheet_mapping():
    from app import CargoCompleto,fila_cargo
    c=CargoCompleto(dni="01234567",contexto="ENTREGA",coordinador="C",nombre="P",cadena="TOTTUS",motivo="Otro",items=[{"indice":0,"cantidad":2,"talla":"34"},{"indice":11,"cantidad":3}])
    row=fila_cargo(c,"fecha","pdf","foto")
    assert len(row)==30
    assert row[4]==1234567 and row[6:8]==[2,34] and row[8:10]==["",""]
    assert row[24]==3
    assert row[26:]==["Otro","pdf",102,"foto"]

def test_write_gate(client,monkeypatch):
    monkeypatch.delenv("ENABLE_CARGO_WRITES",raising=False)
    r=client.post("/api/cargos",auth=("admin","test-only"),data={"cargo":"{}","cargo_id":"test"},files={"foto":("foto.png",b"x"),"firma":("firma.png",b"x")})
    assert r.status_code==503


# Google simulado: guarda archivos y filas en memoria y permite provocar fallos.
import json
from io import BytesIO
from PIL import Image,ImageDraw

class Llamada:
    def __init__(self,fn): self.execute=fn

class GoogleFalso:
    def __init__(self):
        self.archivos=[]
        self.filas=[]
        self.fallo=None
        # Encabezados reales de la hoja, con sus espacios sobrantes.
        self.encabezado="FECHA Y HORA|TIPO DE CARGO|NOMBRE COMPLETO|COORDINADOR|DNI|CADENA|PANTALÓN DRILL|TALLA - PANTALÓN DRILL|POLO ROJO |TALLA - POLO ROJO |CASACA|TALLA - CASACA|BOTAS DE SEGURIDAD|TALLA - BOTAS DE SEGURIDAD|PANTALÓN DE VESTIR|TALLA - PANTALÓN DE VESTIR|BLUSA O CAMISA |TALLA - BLUSA O CAMISA |SACO DE VESTIR|TALLA - SACO DE VESTIR|CORBATA|FOLDER ROJO PARAÍSO|FOTOCHECK CON LANYARD|CASCO BLANCO CON BARBIQUEJO|GUANTES DE SEGURIDAD|ARNÉS|MOTIVO|ENLACE PDF|TOTAL MONTO|FOTO DEL PROMOTOR".split("|")
        self.promotores=[["COORDINADOR","NOMBRE","DNI","CADENA"],["C","P","01234567","TOTTUS"]]
    def __call__(self,service,version): return self
    def spreadsheets(self): return self
    def values(self): return self
    def files(self): return self
    def batchUpdate(self,spreadsheetId,body):
        def ejecutar():
            if self.fallo=="formato": raise TimeoutError()
            self.formatos=body["requests"]
        return Llamada(ejecutar)
    def get(self,spreadsheetId=None,range=None,fileId=None,**kw):
        if fileId: return Llamada(lambda:{"name":"c","mimeType":"application/vnd.google-apps.folder","capabilities":{"canAddChildren":True}})
        if range is None: return Llamada(lambda:{"properties":{"title":"H"},"sheets":[{"properties":{"sheetId":7,"title":"REGISTRO DE CARGOS DIGITALES"}}]})
        if "INFORMACION" in range: values=self.promotores
        elif range.endswith("!A1:AD1"): values=[self.encabezado]
        elif range.endswith("!AB2:AB"): values=[[f[27]] for f in self.filas]
        elif range.endswith("!A2:AD"): values=self.filas
        else: raise AssertionError(range)
        return Llamada(lambda:{"values":values})
    def append(self,body,**kw):
        def ejecutar():
            if self.fallo=="antes de la fila": raise TimeoutError()
            self.filas+=body["values"]
            if self.fallo=="después de la fila": raise TimeoutError()
            return {"updates":{"updatedRange":"'REGISTRO DE CARGOS DIGITALES'!A2:AD2"}}
        return Llamada(ejecutar)
    def list(self,q,**kw):
        if "FIRMAS DIGITALES" in q: return Llamada(lambda:{"files":[{"id":"carpeta"}]})
        return Llamada(lambda:{"files":[f for f in self.archivos if "'"+f["appProperties"]["cargo_id"]+"'" in q]})
    def create(self,body,media_body,**kw):
        def ejecutar():
            if self.fallo==body["appProperties"]["tipo"]: raise TimeoutError()
            n=str(len(self.archivos))
            f={"id":"archivo-"+n+"-id","webViewLink":"https://drive.test/archivo-"+n+"-id/view","trashed":False,"datos":media_body.getbytes(0,media_body.size()),**body}
            self.archivos.append(f)
            return f
        return Llamada(ejecutar)
    def tipos(self): return sorted(f["appProperties"]["tipo"] for f in self.archivos)

@pytest.fixture
def falso(monkeypatch):
    import app
    g=GoogleFalso()
    monkeypatch.setattr(app,"google",g)
    monkeypatch.setenv("ENABLE_CARGO_WRITES","true")
    for k in app.REQUIRED: monkeypatch.setenv(k,"prueba")
    return g

def imagen(formato="PNG",**kw):
    im=Image.new("RGB",(300,100),"white")
    ImageDraw.Draw(im).line([(10,10),(80,80),(180,20)],fill="black",width=4)
    b=BytesIO();im.save(b,format=formato,**kw)
    return b.getvalue()

UID="7d3c1f0e-1111-4222-8333-444455556666"
def registrar(client,foto=None,**cambios):
    cargo=dict(dni="01234567",contexto="ENTREGA",coordinador="C",nombre="P",cadena="TOTTUS",motivo="Otro",items=[{"indice":0,"cantidad":2,"talla":"34"}])
    cargo.update(cambios)
    return client.post("/api/cargos",auth=("admin","test-only"),data={"cargo":json.dumps(cargo),"cargo_id":UID},files={"foto":("foto",foto or imagen("JPEG")),"firma":("firma.png",imagen())})

def test_registro_completo(client,falso):
    foto=imagen("JPEG")
    r=registrar(client,foto)
    assert r.status_code==200 and r.json()["persistido"] and r.json()["total"]==84
    assert falso.tipos()==["firma","foto","pdf"]
    por_tipo={f["appProperties"]["tipo"]:f for f in falso.archivos}
    assert por_tipo["foto"]["datos"]==foto
    assert por_tipo["firma"]["datos"]==imagen()
    assert por_tipo["pdf"]["datos"].startswith(b"%PDF-")
    fila,=falso.filas
    assert len(fila)==30 and fila[1:8]==["ENTREGA","P","C",1234567,"TOTTUS",2,34]
    assert [f["repeatCell"]["range"]["startRowIndex"] for f in falso.formatos]==[1,1]
    assert fila[26:]==["Otro",por_tipo["pdf"]["webViewLink"],84,por_tipo["foto"]["webViewLink"]]

@pytest.mark.parametrize("fallo",["foto","firma","pdf","antes de la fila","después de la fila"])
def test_reintento_tras_fallo(client,falso,fallo):
    falso.fallo=fallo
    assert registrar(client).status_code==502
    falso.fallo=None
    r=registrar(client)
    assert r.status_code==200 and r.json()["persistido"]
    assert len(falso.filas)==1
    assert falso.tipos()==["firma","foto","pdf"]
    assert r.json()["pdf"]==falso.filas[0][27]

def test_reintento_conserva_fecha_del_pdf(client,falso):
    falso.fallo="antes de la fila"
    registrar(client)
    pdf=next(f for f in falso.archivos if f["appProperties"]["tipo"]=="pdf")
    pdf["appProperties"]["fecha"]="2026-01-31T23:59:00-05:00"
    falso.fallo=None
    registrar(client)
    assert falso.filas[0][0]==pytest.approx(46053+(23*60+59)/1440)

def test_reintento_con_datos_corregidos(client,falso):
    falso.fallo="antes de la fila"
    registrar(client)
    falso.fallo=None
    r=registrar(client,items=[{"indice":0,"cantidad":1,"talla":"36"}])
    assert r.status_code==200 and falso.filas[0][6:8]==[1,36]
    # La fila enlaza el PDF nuevo, no el del intento anterior.
    assert falso.filas[0][27]==falso.archivos[-1]["webViewLink"] and len(falso.archivos)==6

def test_cargo_registrado_no_se_sobrescribe(client,falso):
    assert registrar(client).status_code==200
    assert registrar(client).status_code==200
    assert registrar(client,motivo="Cese Laboral").status_code==409
    assert len(falso.filas)==1

def test_foto_mpo_de_celular(client,falso):
    foto=imagen("MPO",save_all=True,append_images=[Image.new("RGB",(300,100),"gray")])
    assert Image.open(BytesIO(foto)).format=="MPO"
    assert registrar(client,foto).status_code==200
    assert next(f for f in falso.archivos if f["appProperties"]["tipo"]=="foto")["name"].endswith(".jpg")

def test_observaciones_con_saltos_de_linea(client,falso,monkeypatch):
    import app
    textos=[]
    original=app.Paragraph
    monkeypatch.setattr(app,"Paragraph",lambda t,*a,**k:textos.append(t) or original(t,*a,**k))
    assert registrar(client,observaciones="primera\nsegunda").status_code==200
    assert "primera" in textos and "segunda" in textos

def test_observaciones_largas_no_impiden_el_pdf(client,falso):
    assert registrar(client,observaciones="a\n"*500).status_code==200

def test_consulta_dni_sin_cero_inicial(client,falso):
    falso.filas=[["f","ENTREGA","P","C","1234567","TOTTUS"]]
    r=client.get("/api/cargos?dni=01234567",auth=("admin","test-only"))
    assert len(r.json()["cargos"])==1

def test_inicio_abre_el_formulario(client):
    r=client.get("/",follow_redirects=False)
    assert r.status_code==307 and r.headers["location"]=="/registro"
    assert client.get("/").status_code==401
    assert 'id="form"' in client.get("/",auth=("admin","test-only")).text

def test_pantalla_de_consulta(client):
    assert client.get("/consulta").status_code==401
    assert "/api/cargos" in client.get("/consulta",auth=("admin","test-only")).text

def test_consulta_devuelve_lo_registrado(client,falso):
    registrar(client,items=[{"indice":0,"cantidad":2,"talla":"34"},{"indice":11,"cantidad":3}])
    cargo,=client.get("/api/cargos?dni=01234567",auth=("admin","test-only")).json()["cargos"]
    assert cargo["items"]==[{"nombre":"Pantalón Drill","cantidad":2,"talla":34},{"nombre":"Guantes de seguridad","cantidad":3,"talla":""}]
    assert cargo["dni"]=="01234567" and cargo["total"]==102 and cargo["pdf"]==falso.filas[0][27]

def test_formato_fallido_no_invalida_el_registro(client,falso):
    falso.fallo="formato"
    assert registrar(client).status_code==200
    assert len(falso.filas)==1

@pytest.mark.parametrize("celda,dni",[("1234567","01234567"),("044711111","44711111"),("01234567","01234567"),("",""),("000","000"),("12345678X","12345678X")])
def test_dni_de_la_hoja(celda,dni):
    from app import normalizar_dni
    assert normalizar_dni(celda)==dni

def test_verificacion_de_google(client,falso):
    r=client.get("/api/google/check",auth=("admin","test-only")).json()
    assert r["registro"] and r["columnas_ok"] and r["folders_ok"] and r["promotores"]==1 and r["dni_invalidos"]==0

def test_columnas_cambiadas_detienen_el_registro(client,falso):
    falso.encabezado[6],falso.encabezado[8]=falso.encabezado[8],falso.encabezado[6]
    assert registrar(client).status_code==409
    assert not falso.filas and not falso.archivos

def test_nombres_de_archivo(client,falso):
    falso.promotores[1][1]="PÉREZ  LÓPEZ: ANA"
    assert registrar(client,nombre="PÉREZ  LÓPEZ: ANA",contexto="DEVOLUCIÓN").status_code==200
    assert sorted(f["name"] for f in falso.archivos)==["CARGO_DEVOLUCION_PÉREZ_LÓPEZ_ANA_01234567.pdf","FIRMA_PÉREZ_LÓPEZ_ANA_01234567.png","PÉREZ_LÓPEZ_ANA_01234567.jpg"]

def test_estilos(client):
    assert client.get("/estilo.css").headers["content-type"].startswith("text/css")
