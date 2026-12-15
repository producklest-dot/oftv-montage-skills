#!/usr/bin/env python3
"""Before/after board: board.py out.png "label|before.png|after.png|metrics text" ..."""
import sys,cv2,numpy as np
rows=[]
for a in sys.argv[2:]:
    lab,b,c,txt=a.split("|"); im=[cv2.resize(cv2.imread(x),(640,360)) for x in (b,c)]
    for i,t in zip(im,("BEFORE","AFTER")): cv2.putText(i,t,(12,30),0,.8,(255,255,255),2)
    bar=np.full((44,1280,3),30,np.uint8); cv2.putText(bar,lab+"  "+txt,(10,29),0,.62,(230,230,230),1,cv2.LINE_AA)
    rows.append(np.vstack([bar,np.hstack(im)]))
cv2.imwrite(sys.argv[1],np.vstack(rows))
