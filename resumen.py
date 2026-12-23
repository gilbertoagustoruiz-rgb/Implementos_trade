"""RESUMEN DE IMPLEMENTOS y PENDIENTES DE DEVOLUCIÓN, calculados a partir de REGISTRO.

Reproduce actualizarResumenImplementos() de la app anterior en Apps Script. Mientras ambas
apps convivan deben dar el mismo resultado, porque cada una reescribe las dos pestañas completas.
"""
import re
import unicodedata
from datetime import datetime

HOJA_RESUMEN="RESUMEN DE IMPLEMENTOS"
HOJA_PENDIENTES="PENDIENTES DE DEVOLUCIÓN"
COLUMNAS_REGISTRO=30

def normalizar(value):
    return "".join(c for c in unicodedata.normalize("NFD",str(value).strip().upper()) if unicodedata.category(c)!="Mn")

def columna_producto(n):
    """Columna de la cantidad en REGISTRO; los siete primeros productos llevan además la talla."""
    return 6+2*n if n<7 else 13+n

def numero(value):
    try: value=float(value)
    except (TypeError,ValueError): return 0
    return int(value) if value.is_integer() else value

def texto(value):
    if isinstance(value,float) and value.is_integer(): value=int(value)
    return str(value).strip()

def serial(value):
    """Fecha como número de serie de Google Sheets; None si no es una fecha."""
    if isinstance(value,(int,float)) and not isinstance(value,bool): return value or None
    m=re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?",str(value).strip())
    if not m: return None
    dia,mes,anio,*hora=(int(x or 0) for x in m.groups())
    try: fecha=datetime(anio,mes,dia,*hora)
    except ValueError: return None
    return (fecha-datetime(1899,12,30)).total_seconds()/86400

def calcular_resumen(filas, catalogo):
    """filas: REGISTRO sin encabezado y con valores sin formato. Devuelve (resumen, pendientes)."""
    precios=[p for _,p,*_ in catalogo]
    grupos,saldos={},{}
    for fila in filas:
        fila=list(fila)+[""]*(COLUMNAS_REGISTRO-len(fila))
        tipo,dni,nombre,coordinador=normalizar(fila[1]),texto(fila[4]),texto(fila[2]),texto(fila[3])
        if not dni or tipo not in ("ENTREGA","DEVOLUCION"): continue
        cadena,fecha=fila[5],serial(fila[0])
        cantidades=[numero(fila[columna_producto(n)]) for n in range(len(catalogo))]
        g=grupos.setdefault((tipo,dni,normalizar(nombre)),{"fecha":None,"nombre":"","coordinador":"","cadena":"","cantidades":[0]*len(catalogo)})
        g["nombre"]=nombre or g["nombre"]
        g["coordinador"]=coordinador or g["coordinador"]
        g["cadena"]=cadena or g["cadena"]
        if fecha and (not g["fecha"] or fecha<g["fecha"]): g["fecha"]=fecha
        g["cantidades"]=[a+b for a,b in zip(g["cantidades"],cantidades)]
        if not nombre: continue
        s=saldos.setdefault(normalizar(nombre),{"fecha":None,"dni":dni,"nombre":nombre,"coordinador":"","cadenas":[],"ENTREGA":[0]*len(catalogo),"DEVOLUCION":[0]*len(catalogo)})
        if tipo=="ENTREGA":
            s["dni"]=dni
            if fecha and (not s["fecha"] or fecha<s["fecha"]): s["fecha"]=fecha
        s["coordinador"]=coordinador or s["coordinador"]
        if texto(cadena) and texto(cadena) not in s["cadenas"]: s["cadenas"].append(texto(cadena))
        s[tipo]=[a+b for a,b in zip(s[tipo],cantidades)]
    def con_precios(cantidades): return [x for par in zip(cantidades,precios) for x in par]
    def monto(cantidades): return sum(c*p for c,p in zip(cantidades,precios))
    resumen=[[g["fecha"] or "",dni,g["nombre"],g["coordinador"],g["cadena"],"DEVOLUCIÓN" if tipo=="DEVOLUCION" else "ENTREGA",*con_precios(g["cantidades"]),monto(g["cantidades"])] for (tipo,dni,_),g in grupos.items()]
    pendientes=[]
    for s in saldos.values():
        saldo=[max(0,e-d) for e,d in zip(s["ENTREGA"],s["DEVOLUCION"])]
        if sum(saldo): pendientes.append([s["fecha"] or "",s["dni"],s["nombre"],s["coordinador"]," / ".join(s["cadenas"]),*con_precios(saldo),sum(saldo),monto(saldo),"PENDIENTE"])
    orden=lambda f:f[0] or float("inf")
    return sorted(resumen,key=orden),sorted(pendientes,key=orden)

def encabezados(catalogo):
    productos=[x for nombre,*_ in catalogo for x in (nombre,"PRECIO")]
    inicio=["FECHA Y HORA","DNI","NOMBRE COMPLETO","COORDINADOR","CADENA"]
    return {HOJA_RESUMEN:inicio+["TIPO DE CARGO"]+productos+["TOTAL MONTO"],
        HOJA_PENDIENTES:inicio+productos+["TOTAL UNIDADES","MONTO PENDIENTE","ESTADO"]}

def _color(hexa): return dict(zip(("red","green","blue"),(int(hexa[i:i+2],16)/255 for i in (0,2,4))))
def _celda(value):
    if value=="" or value is None: return {}
    return {"userEnteredValue":{"numberValue":value} if isinstance(value,(int,float)) else {"stringValue":str(value)}}

def solicitudes(titulo, propiedades, filas):
    """Reescribe la pestaña desde la fila 3. Van en un solo batchUpdate: Google aplica todo o nada."""
    gid,total=propiedades["sheetId"],propiedades["gridProperties"]["rowCount"]
    pendientes=titulo==HOJA_PENDIENTES
    columnas,primer_precio=(34,6) if pendientes else (33,7)
    alto=max(total,len(filas)+2)
    def rango(desde,hasta,a=0,b=columnas): return {"sheetId":gid,"startRowIndex":desde,"endRowIndex":hasta,"startColumnIndex":a,"endColumnIndex":b}
    def formato(r,fmt,campos): return {"repeatCell":{"range":r,"cell":{"userEnteredFormat":fmt},"fields":",".join("userEnteredFormat."+c for c in campos.split(","))}}
    salida=[]
    if alto>total: salida.append({"appendDimension":{"sheetId":gid,"dimension":"ROWS","length":alto-total}})
    if alto==2: return salida
    contenido=filas or ([["NO HAY IMPLEMENTOS PENDIENTES DE DEVOLUCIÓN"]] if pendientes else [])
    salida+=[{"unmergeCells":{"range":rango(2,alto)}},
        {"updateCells":{"range":rango(2,alto),"rows":[{"values":[_celda(v) for v in f]} for f in contenido],"fields":"userEnteredValue"}},
        {"repeatCell":{"range":rango(2,alto),"cell":{},"fields":"userEnteredFormat"}}]
    if not filas: return salida
    fin=len(filas)+2
    borde={"style":"SOLID","color":_color("E0BFC5")}
    rojo,moneda={"foregroundColor":_color("C90024")},{"type":"NUMBER","pattern":'"S/ "#,##0.00'}
    salida.append(formato(rango(2,fin),{"backgroundColor":_color("FFF8E1" if pendientes else "FFFFFF"),"verticalAlignment":"MIDDLE","horizontalAlignment":"CENTER","wrapStrategy":"WRAP","textFormat":{"foregroundColor":_color("333333")},"borders":{k:borde for k in ("top","bottom","left","right")}},"backgroundColor,verticalAlignment,horizontalAlignment,wrapStrategy,textFormat,borders"))
    salida.append(formato(rango(2,fin,0,1),{"numberFormat":{"type":"DATE_TIME","pattern":"dd/MM/yyyy HH:mm"}},"numberFormat"))
    salida.append(formato(rango(2,fin,1,2),{"numberFormat":{"type":"TEXT","pattern":"@"}},"numberFormat"))
    if pendientes:
        salida.append(formato(rango(2,fin,2,3),{"textFormat":{"bold":True},"horizontalAlignment":"LEFT"},"textFormat.bold,horizontalAlignment"))
        salida.append(formato(rango(2,fin,31,34),{"textFormat":{"bold":True}},"textFormat.bold"))
        salida.append(formato(rango(2,fin,33,34),{"textFormat":rojo},"textFormat.foregroundColor"))
    else:
        salida.append(formato(rango(2,fin,32,33),{"textFormat":{"bold":True}},"textFormat.bold"))
        for n,fila in enumerate(filas,2):
            if fila[5]=="DEVOLUCIÓN": salida.append(formato(rango(n,n+1),{"backgroundColor":_color("FCE4E4"),"textFormat":{"foregroundColor":_color("B71C1C")}},"backgroundColor,textFormat.foregroundColor"))
    for col in [primer_precio+2*n for n in range(13)]+[32]:
        salida.append(formato(rango(2,fin,col,col+1),{"numberFormat":moneda,"textFormat":rojo},"numberFormat,textFormat.foregroundColor"))
    return salida
