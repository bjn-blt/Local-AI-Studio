"""Reconstruct and smooth native basic-voxel meshes, preserving the original GLB."""
import datetime
import importlib.util
import json
from pathlib import Path
import struct

import numpy as np
from scipy import ndimage
from job_runtime import ROOT,artifact,digest,progress,save
from input_storage import is_engine_input

def load_glb(path):
    spec=importlib.util.spec_from_file_location('mesh_reader',ROOT/'scripts/automation/generate-extra.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    parsed=module.parse_glb(path);data=np.load(parsed['geometry_arrays']);return data['vertices'].copy(),data['faces'].copy()

def topology(v,f):
    edges=np.sort(np.concatenate([f[:,[0,1]],f[:,[1,2]],f[:,[2,0]]]),axis=1);_,counts=np.unique(edges,axis=0,return_counts=True)
    areas=np.linalg.norm(np.cross(v[f[:,1]]-v[f[:,0]],v[f[:,2]]-v[f[:,0]]),axis=1)
    return {'vertices':len(v),'triangles':len(f),'boundary_edges':int((counts==1).sum()),'nonmanifold_edges':int((counts>2).sum()),'degenerate_triangles':int((areas==0).sum()),'near_zero_area_triangles_below_1e_10':int((areas<1e-10).sum()),'all_edges_two_faces':bool((counts==2).all())}

def voxel_volume(v,f):
    differences=[]
    for axis in range(3):
        delta=np.diff(np.unique(v[:,axis]));differences.extend(delta[delta>1e-5].tolist())
    step=float(np.median(differences));origin=v.min(axis=0)
    grid=np.rint((v-origin)/step).astype(np.int32)
    if step<=0 or np.max(np.abs((v-origin)/step-grid))>.003 or grid.max()>512:raise ValueError('Cleanup supports regular basic-voxel GLBs; use the basic converter')
    tri=grid[f];span=tri.max(axis=1)-tri.min(axis=1)
    # Ray parity across exact X-normal exposed voxel quads. Two triangles per quad.
    selected=tri[(span[:,0]==0)&(span[:,1]==1)&(span[:,2]==1)]
    if len(selected)<20:raise ValueError('No regular voxel faces found')
    crossings=np.unique(selected.min(axis=1),axis=0);extent=grid.max(axis=0)
    boundary=np.zeros((extent[0]+1,extent[1],extent[2]),dtype=bool)
    boundary[crossings[:,0],crossings[:,1],crossings[:,2]]=True
    if np.any(boundary.sum(axis=0)%2):raise ValueError('Voxel mesh has unclosed X rays; refusing speculative fill')
    volume=np.logical_xor.accumulate(boundary,axis=0)[:-1]
    return volume,origin,step

def surface(field,level=.51):
    corners=np.array([[0,0,0],[1,0,0],[1,1,0],[0,1,0],[0,0,1],[1,0,1],[1,1,1],[0,1,1]],dtype=np.int32)
    tet_indices=np.array([[0,5,1,6],[0,1,2,6],[0,2,3,6],[0,3,7,6],[0,7,4,6],[0,4,5,6]])
    size=np.array(field.shape)-1
    values=np.stack([field[c[0]:c[0]+size[0],c[1]:c[1]+size[1],c[2]:c[2]+size[2]] for c in corners],axis=-1)
    active=(values.min(axis=-1)<level)&(values.max(axis=-1)>level)
    cells=np.argwhere(active);values=values[active];positions=cells[:,None,:]+corners[None,:,:]
    triangles=[]
    for tetra in tet_indices:
        val=values[:,tetra];pos=positions[:,tetra,:].astype(np.float64);masks=((val>level)*np.array([1,2,4,8])).sum(axis=1)
        for mask in range(1,15):
            indices=np.flatnonzero(masks==mask)
            if not len(indices):continue
            inside=[i for i in range(4) if mask&(1<<i)];outside=[i for i in range(4) if not mask&(1<<i)]
            def edge(a,b):
                pa=pos[indices,a];pb=pos[indices,b];va=val[indices,a].astype(np.float64);vb=val[indices,b].astype(np.float64)
                # Canonical endpoint order makes shared-edge interpolation bit-identical.
                ida=np.ravel_multi_index(pa.astype(int).T,field.shape);idb=np.ravel_multi_index(pb.astype(int).T,field.shape);flip=ida>idb
                pa,pb=np.where(flip[:,None],pb,pa),np.where(flip[:,None],pa,pb)
                va,vb=np.where(flip,vb,va),np.where(flip,va,vb)
                t=(level-va)/(vb-va);return pa+(pb-pa)*t[:,None]
            if len(inside)==1:
                a=inside[0];points=[edge(a,b) for b in outside];parts=[np.stack(points,axis=1)]
            elif len(inside)==3:
                a=outside[0];points=[edge(a,b) for b in inside];parts=[np.stack(points,axis=1)]
            else:
                a,b=inside;c,d=outside;p0=edge(a,c);p1=edge(a,d);p2=edge(b,c);p3=edge(b,d)
                parts=[np.stack([p0,p1,p2],axis=1),np.stack([p1,p3,p2],axis=1)]
            outward=pos[indices][:,outside,:].mean(axis=1)-pos[indices][:,inside,:].mean(axis=1)
            for part in parts:
                normals=np.cross(part[:,1]-part[:,0],part[:,2]-part[:,0]);reverse=(normals*outward).sum(axis=1)<0
                part[reverse]=part[reverse][:,[0,2,1]];triangles.append(part)
    packed=np.concatenate(triangles,axis=0)
    # Shared edges can differ by floating point ordering; stable coordinate weld.
    vertices,inverse=np.unique(packed.reshape(-1,3),axis=0,return_inverse=True)
    faces=inverse.reshape(-1,3)
    keep=(faces[:,0]!=faces[:,1])&(faces[:,1]!=faces[:,2])&(faces[:,0]!=faces[:,2]);faces=faces[keep]
    _,unique=np.unique(np.sort(faces,axis=1),axis=0,return_index=True);return vertices,faces[np.sort(unique)]

def write_glb(path,v,f):
    v=np.asarray(v,dtype='<f4');f=np.asarray(f,dtype='<u4')
    normal=np.cross(v[f[:,1]]-v[f[:,0]],v[f[:,2]]-v[f[:,0]]);normals=np.zeros_like(v)
    for axis in range(3):
        for corner in range(3):normals[:,axis]+=np.bincount(f[:,corner],weights=normal[:,axis],minlength=len(v)).astype(np.float32)
    normals/=np.maximum(np.linalg.norm(normals,axis=1)[:,None],1e-10)
    parts=[v.tobytes(),normals.astype('<f4').tobytes(),f.tobytes()];offsets=[0,len(parts[0]),len(parts[0])+len(parts[1])];blob=b''.join(parts)
    doc={'asset':{'version':'2.0','generator':'C AI CPU voxel cleanup'},'scene':0,'scenes':[{'nodes':[0]}],'nodes':[{'mesh':0}],'meshes':[{'primitives':[{'attributes':{'POSITION':0,'NORMAL':1},'indices':2,'mode':4}]}],
         'buffers':[{'byteLength':len(blob)}],'bufferViews':[{'buffer':0,'byteOffset':offset,'byteLength':len(part),'target':34963 if i==2 else 34962} for i,(offset,part) in enumerate(zip(offsets,parts))],
         'accessors':[{'bufferView':0,'componentType':5126,'count':len(v),'type':'VEC3','min':v.min(axis=0).tolist(),'max':v.max(axis=0).tolist()},{'bufferView':1,'componentType':5126,'count':len(v),'type':'VEC3'},{'bufferView':2,'componentType':5125,'count':f.size,'type':'SCALAR'}]}
    header=json.dumps(doc,separators=(',',':')).encode();header+=b' '*((-len(header))%4);blob+=b'\0'*((-len(blob))%4)
    raw=struct.pack('<4sII',b'glTF',2,12+8+len(header)+8+len(blob))+struct.pack('<II',len(header),0x4e4f534a)+header+struct.pack('<II',len(blob),0x004e4942)+blob
    with path.open('xb') as stream:stream.write(raw)

def repair(source,work):
    source=Path(source).resolve()
    output_root=ROOT/'outputs'
    if not (output_root.resolve()==output_root and source.is_relative_to(output_root) or is_engine_input(source,ROOT,'meshes')) or source.suffix.lower()!='.glb':raise ValueError('Use an uploaded basic voxel GLB')
    progress('mesh_cleanup','Reconstructing the voxel surface')
    v,f=load_glb(source);volume,origin,step=voxel_volume(v,f)
    # A one-cell shell can disappear under smoothing. Thicken by one cell
    # before closing the observed narrow cracks; preserve the original export.
    volume=np.pad(volume,5);volume=ndimage.binary_dilation(volume,iterations=1)
    volume=ndimage.binary_closing(volume,iterations=1)
    labels,n=ndimage.label(volume);counts=np.bincount(labels.ravel());counts[0]=0;volume=labels==counts.argmax()
    volume=ndimage.binary_fill_holes(volume)
    scalar=ndimage.gaussian_filter(volume.astype(np.float32),sigma=.8)
    vertices,faces=surface(scalar);vertices=((vertices-5)*step+origin).astype(np.float32)
    review=topology(vertices,faces)
    if not review['all_edges_two_faces'] or review['degenerate_triangles']:raise ValueError('Cleanup failed manifold checks; original preserved: '+json.dumps(review))
    out=Path(work)/('mesh-cleaned-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.glb');out.parent.mkdir(parents=True,exist_ok=True);write_glb(out,vertices,faces)
    np.savez_compressed(out.with_suffix('.preview.npz'),vertices=vertices,faces=faces)
    source_info=artifact(source) if source.is_relative_to((ROOT/'outputs').resolve()) else {'path':str(source),'bytes':source.stat().st_size,'sha256':digest(source),'label':'Input mesh'}
    result={'path':str(out),'source':source_info,'topology':review,'method':'Exact voxel ray parity, one-cell thickening, largest connected component, closing/fill, Gaussian sigma0.8 smoothing, marching tetrahedra; original retained.','limitations':['Geometry changes and small details may be lost.','Two-face edge manifold checks do not certify wall thickness, self-intersections or printability.','No texture generation.']}
    save(out.with_suffix('.json'),result);return result

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('source',type=Path);parser.add_argument('--output-directory',type=Path,default=ROOT/'outputs/3d');args=parser.parse_args();print(json.dumps(repair(args.source,args.output_directory),indent=2))
