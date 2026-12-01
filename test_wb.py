import numpy as np, imaging as I
a = np.zeros((40, 40, 3), np.uint8); a[...] = (200, 160, 120)          # warm cast
g = I.wb_gray_world(a); o = I.apply_wb(a, g)
assert abs(int(o[0, 0, 0]) - int(o[0, 0, 2])) <= 2 and abs(int(o[0, 0, 1]) - int(o[0, 0, 0])) <= 2, o[0, 0]
assert max(g) == 1.0 and min(g) >= 0.25
g2 = I.wb_from_point((200, 160, 120)); o2 = I.apply_wb(a, g2); assert len(set(o2[0, 0].tolist())) <= 2
assert I.wb_white_patch(a)[2] == 1.0 or max(I.wb_white_patch(a)) == 1.0
assert I.apply_wb(a, None) is a and I.apply_wb(a, (1, 1, 1)) is a
w = I.wb_manual(50, 0); assert w[0] > w[2]                              # warmer: red kept, blue lowered
w = I.wb_manual(0, 50); assert w[1] < w[0]                              # magenta: green lowered
gray = np.zeros((4, 4), np.uint16); assert I.apply_wb(gray, (0.5, 1, 1)) is gray
lv = [a]; r = I.render_region(lv, dict(level=0, x0=0, y0=0, x1=10, y1=10), wb=g)
assert r.shape == (10, 10, 3) and abs(int(r[0, 0, 0]) - int(r[0, 0, 2])) <= 2
print("white balance OK")
