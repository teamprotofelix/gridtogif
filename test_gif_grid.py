import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from PIL import Image, ImageDraw
from gif_grid import grid_layout, frame_order, save_gif, load_image, make_frame

class Tests(unittest.TestCase):
    def test_grid(self):
        l=grid_layout(105,83,2,3,2,3)
        self.assertEqual(l.size,(31,38))
        self.assertEqual(l.remainder,(2,0))
        self.assertEqual(l.boxes[-1],(70,43,101,81))
        self.assertTrue(all((c-a,d-b)==l.size for a,b,c,d in l.boxes))
    def test_orders(self):
        l=grid_layout(60,40,2,3)
        self.assertEqual(frame_order(l),[0,1,2,3,4,5])
        self.assertEqual(frame_order(l,True),[0,3,1,4,2,5])
        self.assertEqual(frame_order(l,reverse=True,limit=4,pingpong=True),[5,4,3,2,3,4])
        self.assertEqual(frame_order(l,limit=1,pingpong=True),[0])
        with self.assertRaises(ValueError): frame_order(l,limit=7)
    def test_invalid(self):
        for args in [(4,4,0,3),(4,4,2,2,2),(4,4,2,2,0,9),(4,4,13,1)]:
            with self.assertRaises(ValueError): grid_layout(*args)
    def test_gif(self):
        l=grid_layout(90,60,2,3)
        img=Image.new('RGBA',(90,60)); d=ImageDraw.Draw(img)
        colors=['red','green','blue','yellow','purple','orange']
        for (a,b,c,e),col in zip(l.boxes,colors): d.rectangle((a,b,c-1,e-1),fill=col)
        with TemporaryDirectory() as td:
            for infinite in (True,False):
                p=Path(td)/'한글 이름.gif'
                seq=frame_order(l,True,True,5,True)
                save_gif(img,l,seq,p,120,20,infinite)
                with Image.open(p) as g:
                    self.assertEqual(g.size,(20,20)); self.assertEqual(g.n_frames,len(seq))
                    self.assertEqual(g.info.get('loop'),0 if infinite else None)
                    for n,i in enumerate(seq):
                        g.seek(n); self.assertEqual(g.info['duration'],120)
                        self.assertEqual(g.convert('RGB').getpixel((5,5)),make_frame(img,l.boxes[i],(20,20)).getpixel((5,5)))
    def test_identical(self):
        l=grid_layout(20,10,1,2); img=Image.new('RGBA',(20,10),'red')
        with TemporaryDirectory() as td:
            p=Path(td)/'same.gif'; save_gif(img,l,[0,1],p,200)
            with Image.open(p) as g:
                self.assertEqual(sum((g.seek(i),g.info['duration'])[1] for i in range(g.n_frames)),400)
    def test_alpha(self):
        img=Image.new('RGBA',(3,3),(255,0,0,0))
        self.assertEqual(make_frame(img,(0,0,3,3),(3,3),'white').getpixel((0,0)),(255,255,255))
        self.assertEqual(make_frame(img,(0,0,3,3),(3,3),'black').getpixel((0,0)),(0,0,0))

if __name__=='__main__': unittest.main()
