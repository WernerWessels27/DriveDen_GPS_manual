
import { fromUrl } from 'geotiff';

// Meta/WRI CHMv2: open CC BY 4.0 canopy-height COGs, zoom-10 quadkeys.
const ROOT='https://dataforgood-fb-data.s3.us-east-1.amazonaws.com/forests/v2/global/dinov3_global_chm_v2_ml3/chm/';
const R=6378137,M=Math.PI*R,TILES=1024;
const mx=lng=>lng*M/180;
const my=lat=>R*Math.asinh(Math.tan(lat*Math.PI/180));
function quadkey(x,y){let key='';for(let b=9;b>=0;b--)key+=((x>>b)&1)+2*((y>>b)&1);return key;}
export const canopyAttribution={
  source:'Meta and World Resources Institute (WRI), 2026. Version 2 High Resolution Canopy Height Maps (CHMv2). Source imagery for CHM © 2016 Vantor.',
  url:'https://registry.opendata.aws/dataforgood-fb-forestsv2/',
  licence:'CC BY 4.0',licenceUrl:'https://creativecommons.org/licenses/by/4.0/'
};
export function validateCanopyRequest(body){
  const {north,south,east,west,width,height}=body||{};
  if(![north,south,east,west,width,height].every(Number.isFinite)||north<=south||east<=west||south< -35.6||north> -21||west<16||east>34||!Number.isInteger(width)||!Number.isInteger(height)||width<4||height<4||width>1100||height>1100||width*height>1210000)throw Error('Select a valid South African hole for canopy detection.');
  const mid=(north+south)/2,spanX=(east-west)*111320*Math.cos(mid*Math.PI/180),spanY=(north-south)*111132;
  if(spanX>1800||spanY>1800||spanX<2||spanY<2)throw Error('Canopy detection is limited to one hole at a time (up to 1.8 km per axis).');
  return {north,south,east,west,width,height};
}
export async function readCanopyGrid(body,{open=fromUrl,signal=AbortSignal.timeout(60000)}={}){
  const {north,south,east,west,width,height}=validateCanopyRequest(body);
  const x0=mx(west),x1=mx(east),y0=my(north),y1=my(south);
  const xs=Array.from({length:width},(_,i)=>x0+(x1-x0)*(i+.5)/width);
  const ys=Array.from({length:height},(_,i)=>y0+(y1-y0)*(i+.5)/height);
  const groups=(arr,fn)=>{const g=new Map();arr.forEach((v,i)=>{const tile=fn(v);if(!g.has(tile))g.set(tile,[]);g.get(tile).push(i);});return g;};
  const xGroups=groups(xs,x=>Math.floor((x+M)/(2*M)*TILES)),yGroups=groups(ys,y=>Math.floor((M-y)/(2*M)*TILES));
  const grid=new Uint8Array(width*height).fill(255),failed=[],tiles=[];
  for(const [tx,cols] of xGroups)for(const [ty,rows] of yGroups){
    const key=quadkey(tx,ty);
    try{
      signal.throwIfAborted();
      const tiff=await open(ROOT+key+'.tif',{allowFullFile:false,blockSize:65536,cacheSize:32},signal);
      const image=await tiff.getImage(),bb=await image.getBoundingBox(),keys=await image.getGeoKeys();
      if(keys.ProjectedCSTypeGeoKey!==3857)throw Error('Unexpected canopy projection.');
      const iw=image.getWidth(),ih=image.getHeight(),rx=(bb[2]-bb[0])/iw,ry=(bb[3]-bb[1])/ih;
      if(!Number.isFinite(rx)||!Number.isFinite(ry)||rx<=0||ry<=0||rx>5||ry>5)throw Error('Unexpected canopy raster scale.');
      const ci=cols.map(i=>Math.floor((xs[i]-bb[0])/rx)),ri=rows.map(i=>Math.floor((bb[3]-ys[i])/ry));
      const va=ci.filter(i=>i>=0&&i<iw),vb=ri.filter(i=>i>=0&&i<ih);
      if(!va.length||!vb.length)throw Error('Canopy tile does not intersect hole.');
      const minX=Math.min(...va),maxX=Math.max(...va)+1,minY=Math.min(...vb),maxY=Math.max(...vb)+1,ww=maxX-minX,hh=maxY-minY;
      if(ww*hh>6000000)throw Error('Canopy crop too large.');
      const raster=await image.readRasters({window:[minX,minY,maxX,maxY],samples:[0],interleave:true,signal});
      const nodata=await image.getGDALNoData();
      for(let r=0;r<rows.length;r++)for(let c=0;c<cols.length;c++){
        const sx=ci[c],sy=ri[r];if(sx<minX||sx>=maxX||sy<minY||sy>=maxY)continue;
        const v=raster[(sy-minY)*ww+sx-minX];
        if(Number.isFinite(v)&&v>=0&&v<255&&(nodata===null||v!==nodata))grid[rows[r]*width+cols[c]]=Math.round(v);
      }
      tiles.push(key);
    }catch(e){failed.push(key);console.warn('Canopy tile read failed',key,String(e?.message||e).slice(0,180));}
  }
  const count=grid.reduce((n,v)=>n+(v!==255),0);
  if(!count)throw Error(signal.aborted?'Canopy request timed out. Retry shortly.':'No canopy raster available for this hole, or the public data service could not be reached.');
  return {width,height,data:Buffer.from(grid).toString('base64'),coverage:count/grid.length,tiles,failed,attribution:{...canopyAttribution,accessed:new Date().toISOString().slice(0,10)}};
}
