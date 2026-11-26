"""Conservative optical-flow blending of verified, adjacent subtitle repairs."""
import cv2
import numpy as np


class TemporalStabilizer:
    def __init__(self):
        self.previous=None
        self.last_used=False
        self.blended_frames=0
        self.rejected_frames=0

    def reset(self):
        self.previous=None
        self.last_used=False

    def remember(self,original,repaired,mask,signature):
        self.previous=(original.copy(),repaired.copy(),mask.copy(),signature)

    def apply(self,original,repaired,mask,signature):
        self.last_used=False
        previous=self.previous
        result=repaired
        if previous is not None and previous[0].shape==original.shape and previous[3]==signature:
            old,clean,old_mask,_=previous
            height,width=mask.shape
            factor=min(1.,384/width,256/height)
            size=(max(16,round(width*factor)),max(16,round(height*factor)))
            current_small=cv2.resize(original,size)
            old_small=cv2.resize(old,size)
            current_gray=cv2.cvtColor(current_small,cv2.COLOR_BGR2GRAY)
            old_gray=cv2.cvtColor(old_small,cv2.COLOR_BGR2GRAY)
            backward=cv2.calcOpticalFlowFarneback(current_gray,old_gray,None,.5,3,15,3,5,1.2,0)
            forward=cv2.calcOpticalFlowFarneback(old_gray,current_gray,None,.5,3,15,3,5,1.2,0)
            yy,xx=np.mgrid[:size[1],:size[0]].astype(np.float32)
            map_x=xx+backward[:,:,0];map_y=yy+backward[:,:,1]
            inside=(map_x>=1)&(map_x<size[0]-2)&(map_y>=1)&(map_y<size[1]-2)
            old_warp=cv2.remap(old_small,map_x,map_y,cv2.INTER_LINEAR)
            old_mask_small=cv2.resize(old_mask,size,interpolation=cv2.INTER_NEAREST)
            warped_mask=cv2.remap(old_mask_small,map_x,map_y,cv2.INTER_NEAREST)
            small_mask=cv2.resize(mask,size,interpolation=cv2.INTER_NEAREST)
            outside=(small_mask==0)&(warped_mask==0)&inside
            difference=np.abs(old_warp.astype(np.float32)-current_small.astype(np.float32)).max(axis=2)
            values=difference[outside]
            # Cuts, exposure changes and occlusions must not drag old repairs forward.
            if values.size>100 and np.mean(values)<15 and np.percentile(values,90)<35:
                confidence=cv2.remap(forward,map_x,map_y,cv2.INTER_LINEAR)+backward
                consistent=np.linalg.norm(confidence,axis=2)<1.5
                coverage=cv2.blur(outside.astype(np.float32),(31,31))
                local_error=cv2.blur(difference*outside,(31,31))/np.maximum(coverage,.001)
                valid=inside&consistent&(coverage>.05)&(local_error<18)
                large_flow=cv2.resize(backward,(width,height))
                large_flow[:,:,0]*=width/size[0];large_flow[:,:,1]*=height/size[1]
                yy_full,xx_full=np.mgrid[:height,:width].astype(np.float32)
                px=xx_full+large_flow[:,:,0];py=yy_full+large_flow[:,:,1]
                safe_old=cv2.erode(old_mask,np.ones((5,5),np.uint8))
                overlap=(cv2.remap(safe_old,px,py,cv2.INTER_NEAREST)>0)&(mask>0)
                valid=cv2.resize(valid.astype(np.uint8),(width,height),interpolation=cv2.INTER_NEAREST)>0
                alpha=cv2.GaussianBlur((valid&overlap).astype(np.float32),(5,5),0)*.45
                alpha[mask==0]=0
                if np.any(alpha>.1):
                    warped_clean=cv2.remap(clean,px,py,cv2.INTER_LINEAR)
                    result=np.clip(repaired*(1-alpha[:,:,None])+warped_clean*alpha[:,:,None],0,255).astype(np.uint8)
                    self.last_used=True
                    self.blended_frames+=1
            if not self.last_used:self.rejected_frames+=1
        elif previous is not None:
            self.rejected_frames+=1
        self.remember(original,result,mask,signature)
        return result
