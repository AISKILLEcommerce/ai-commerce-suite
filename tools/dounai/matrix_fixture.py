"""Small indexed MJPEG test cards. Local simulation only."""
import io,struct
from PIL import ImageDraw
def u(*args):return struct.pack('<'+'I'*len(args),*args)
def chunk(tag,body):return tag+u(len(body))+body+b'\0'*(len(body)%2)
def avi(path,base):
    w,h=base.size
    frames=[]
    for i in range(5):
        x=io.BytesIO();im=base.copy();ImageDraw.Draw(im).rectangle([8,115,12+i*20,120],fill='white')
        im.save(x,format='JPEG',quality=80);frames.append(x.getvalue())
    size=max(map(len,frames))
    header=u(200000,size*5,0,16,5,0,1,size,w,h,0,0,0,0)
    stream=b'vidsMJPG'+u(0,0,0,1,5,0,5,size,0xffffffff,0)+struct.pack('<hhhh',0,0,w,h)
    fmt=u(40,w,h)+struct.pack('<HH',1,24)+b'MJPG'+u(w*h*3,0,0,0,0)
    hd=chunk(b'LIST',b'hdrl'+chunk(b'avih',header)+chunk(b'LIST',b'strl'+chunk(b'strh',stream)+chunk(b'strf',fmt)))
    movie=b'movi';index=b''
    for frame in frames:
        index+=b'00dc'+u(16,len(movie),len(frame))
        movie+=chunk(b'00dc',frame)
    path.write_bytes(chunk(b'RIFF',b'AVI '+hd+chunk(b'LIST',movie)+chunk(b'idx1',index)))
