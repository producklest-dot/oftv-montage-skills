- Cutter extras: cut only between words (w_in/w_out + pads), never inside a word; no shot with usable:false. After the edl
  critics PASS, render a low-res proxy (50_build/proxy.mp4, 540p, fast) for the story/pace critic; only then `Project.lock_edl()`.
  On a later change: edit only the named clip rows, re-run critics on those seams, re-lock.
