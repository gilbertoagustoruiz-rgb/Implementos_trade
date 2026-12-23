// Selección de implementos compartida por el registro y la rectificación.
const canales={'TOTTUS':'AUTO','FALABELLA':'TXD','RIPLEY':'TXD','PLAZA VEA':'AUTO','OECHSLE':'TXD','CENCOSUD':'AUTO','ESTILOS':'TXD','CONECTA':'AUTO','SODIMAC':'AUTO','HIRAOKA':'TXD'};
const permitidos={AUTO:[0,1,2,3,8,9,10,11,12],TXD:[4,5,6,7,8,9]};
const tallas=i=>[0,4].includes(i)?['28','30','32','34','36','38','40','42','44']:i===3?['36','37','38','39','40','41','42','43','44','45']:['S','M','L','XL','XXL','XXXL'];
const normalizar=t=>t.trim().normalize('NFD').replace(/[\u0300-\u036f]/g,'').toUpperCase();

function crearImplementos(contenedor,totalEl,catalogo){
  let filas=[],tipo='ENTREGA';
  const cantidad=f=>f.q.disabled||!(f.q.valueAsNumber>0)?0:f.q.valueAsNumber;
  function actualizar(){
    totalEl.textContent='S/ '+filas.reduce((s,f)=>s+cantidad(f)*f.x.precio,0).toFixed(2);
    for(const f of filas)f.d.classList.toggle('elegido',cantidad(f)>0);
  }
  function fijarTipo(nuevo){
    tipo=nuevo;
    for(const f of filas){
      const max=tipo==='ENTREGA'?f.x.max_entrega:f.x.max_devolucion;
      f.q.max=max;f.texto.textContent='Cantidad (máx. '+max+')';
      if(f.q.valueAsNumber>max)f.q.value=max;
    }
    actualizar();
  }
  function tarjeta(x){
    const d=document.createElement('div');d.className='producto';
    const nombre=document.createElement('div'),titulo=document.createElement('strong'),precio=document.createElement('small');
    titulo.textContent=x.nombre;precio.textContent='S/ '+x.precio.toFixed(2);nombre.append(titulo,precio);
    const q=document.createElement('input');q.type='number';q.inputMode='numeric';q.min=0;q.step=1;q.value=0;q.id='q'+x.indice;q.disabled=x.talla;
    q.oninput=()=>{if(q.valueAsNumber>Number(q.max))q.value=q.max;if(q.valueAsNumber<0)q.value=0;actualizar()};
    const etiquetaTalla=document.createElement('label'),etiquetaCantidad=document.createElement('label'),texto=document.createElement('span');
    etiquetaCantidad.append(texto,q);
    const t=document.createElement(x.talla?'select':'input');
    if(x.talla){
      t.id='t'+x.indice;t.add(new Option('Ninguno',''));
      for(const s of tallas(x.indice))t.add(new Option(s,s));
      t.onchange=()=>{q.disabled=!t.value;if(!t.value)q.value=0;else if(!(q.valueAsNumber>0))q.value=1;actualizar()};
    }else{t.value='No aplica';t.disabled=true}
    etiquetaTalla.append('Talla',t);
    d.append(nombre,etiquetaTalla,etiquetaCantidad);
    return {x,d,q,t,texto};
  }
  return {
    fijarTipo,
    mostrar(cadena,iniciales=[]){
      const canal=canales[normalizar(cadena)];
      filas=canal?catalogo.filter(x=>permitidos[canal].includes(x.indice)).map(tarjeta):[];
      if(canal)contenedor.replaceChildren(...filas.map(f=>f.d));
      else{
        const p=document.createElement('p');p.className='aviso';
        p.textContent=cadena?'La cadena '+cadena+' no tiene implementos configurados.':'Selecciona una cadena para visualizar los implementos correspondientes.';
        contenedor.replaceChildren(p);
      }
      for(const i of iniciales){
        const f=filas.find(f=>f.x.indice===i.indice);if(!f)continue;
        if(f.x.talla){f.t.value=String(i.talla);f.q.disabled=!f.t.value}
        f.q.value=i.cantidad;
      }
      fijarTipo(tipo);
    },
    items:()=>filas.filter(f=>cantidad(f)).map(f=>({indice:f.x.indice,cantidad:cantidad(f),talla:f.x.talla?f.t.value:''})),
    problema(){
      const falta=filas.find(f=>f.x.talla&&f.t.value&&!cantidad(f));
      if(falta)return 'Indica la cantidad de '+falta.x.nombre;
      return filas.some(cantidad)?'':'Selecciona al menos un implemento';
    }
  };
}
