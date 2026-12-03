from fastapi.testclient import TestClient
from app import app
import pytest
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
    assert row[6:8]==[2,"34"]
    assert row[24]==3
    assert row[26:]==["Otro","pdf",102,"foto"]

def test_write_gate(client,monkeypatch):
    monkeypatch.delenv("ENABLE_CARGO_WRITES",raising=False)
    r=client.post("/api/cargos",auth=("admin","test-only"),data={"cargo":"{}","cargo_id":"test"},files={"foto":("foto.png",b"x"),"firma":("firma.png",b"x")})
    assert r.status_code==503
