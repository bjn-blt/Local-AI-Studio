"""Exact-mask color editing for cases where diffusion color adherence fails."""
import colorsys
import datetime
from pathlib import Path
import re
import numpy as np
from PIL import Image
from job_runtime import artifact,project_file,save

def recolor(image,mask,color,work):
    if not re.fullmatch(r'#[0-9a-fA-F]{6}',color):raise ValueError('Color must be #RRGGBB')
    source=project_file(image,images=True);mask_path=project_file(mask,images=True)
    im=Image.open(source).convert('RGB');weight=np.asarray(Image.open(mask_path).convert('L'),dtype=np.float32)/255
    pixels=np.asarray(im);rgb=pixels.astype(np.float32)/255
    if weight.shape!=pixels.shape[:2] or not (weight>0).any():raise ValueError('Mask dimensions must match and contain selected pixels')
    target=tuple(int(color[i:i+2],16)/255 for i in (1,3,5));h,_,s=colorsys.rgb_to_hls(*target)
    light=(rgb.max(axis=2)+rgb.min(axis=2))/2;q=np.where(light<.5,light*(1+s),light+s-light*s);p=2*light-q
    def channel(t):
        t=t%1
        if t<1/6:return p+(q-p)*6*t
        if t<.5:return q
        if t<2/3:return p+(q-p)*(2/3-t)*6
        return p
    edited=np.stack([channel(h+1/3),channel(h),channel(h-1/3)],axis=2)
    output=np.round(np.clip(rgb*(1-weight[:,:,None])+edited*weight[:,:,None],0,1)*255).astype(np.uint8)
    if not np.array_equal(output[weight==0],pixels[weight==0]):raise RuntimeError('Unselected pixels changed')
    path=Path(work)/('recolored-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.png');Image.fromarray(output).save(path)
    result={'artifacts':[artifact(path)],'source':str(source),'mask':str(mask_path),'color':color,'method':'Deterministic HLS hue/saturation replacement with source lightness and mask blending; no diffusion or object reconstruction.','outside_mask_exact':True,'selected_mean_rgb':output[weight>.5].mean(axis=0).tolist()}
    save(path.with_suffix('.json'),result);return result
