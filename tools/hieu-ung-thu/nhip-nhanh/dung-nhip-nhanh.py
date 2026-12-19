#!/usr/bin/env python3
"""Thử nghiệm (chưa vào studio): dựng nhịp nhanh theo phách nhạc.

Nhiều cảnh rất ngắn (mỗi cảnh nửa phách, khoảng 0,2 s), rồi một cảnh chậm 0,5x ở đoạn đáng khoe, rồi
cảnh kết tối dần. Mỗi cảnh được cắt đúng số khung (chia theo phách) để cú cắt rơi đúng nhịp.

  python dung-nhip-nhanh.py cau-hinh.json
  (xem cau-hinh-vi-du.json; chu_ky và pha lấy từ do-phach.py)

Cấu hình (JSON):
  nguon      thư mục clip gốc (chỉ đọc)
  nhac       file nhạc
  chu_ky     giây mỗi phách;  pha  giây của phách đầu trong file nhạc (nhạc được cắt từ đó)
  fps        số khung/giây (mặc định 30);  tat_dan  giây tối dần cuối (mặc định 1,25)
  ra         file mp4 ra;  tmp  thư mục tạm
  canh       danh sách cảnh: file, bat_dau (giây trong clip gốc), phach (độ dài tính bằng phách,
             0,5 = nửa phách), toc_do (1 hoặc 0,5; mặc định 1)
Cần: ffmpeg trên PATH (hoặc biến FFMPEG). Clip dọc, xoay theo metadata: ffmpeg tự xoay.
"""
import json
import os
import subprocess
import sys

FFMPEG = os.environ.get("FFMPEG", "ffmpeg")


def main(duong_dan):
    cfg = json.load(open(duong_dan, encoding="utf-8"))
    nguon, nhac = cfg["nguon"], cfg["nhac"]
    chu_ky, pha = cfg["chu_ky"], cfg.get("pha", 0.0)
    fps = cfg.get("fps", 30)
    tat_dan = cfg.get("tat_dan", 1.25)
    ra = cfg["ra"]
    tmp = cfg.get("tmp", "tmp")
    os.makedirs(tmp, exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(ra)), exist_ok=True)

    def khung(t):
        return int(round(t * fps))

    canh, t_phach, truoc, phan = cfg["canh"], 0.0, 0, []
    for i, c in enumerate(canh):
        t0, t_phach = t_phach * chu_ky, t_phach + c["phach"]
        t1 = t_phach * chu_ky
        f0, f1 = khung(t0), khung(t1)
        assert f0 == truoc, (f0, truoc)
        truoc = f1
        n = f1 - f0
        toc = c.get("toc_do", 1.0)
        vf = f"fps={fps}" if toc == 1.0 else f"setpts={1.0 / toc}*(PTS-STARTPTS),fps={fps}"
        vf += ",scale=1080:1920:flags=lanczos,setsar=1,format=yuv420p,tpad=stop_mode=clone:stop=10"
        out = os.path.join(tmp, "s%02d.mp4" % i)
        subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", "%.3f" % c["bat_dau"], "-i", os.path.join(nguon, c["file"]),
                        "-an", "-vf", vf, "-frames:v", str(n), "-c:v", "libx264", "-crf", "10", "-preset", "fast",
                        "-r", str(fps), "-pix_fmt", "yuv420p", out], check=True)
        phan.append(out)
    tong = truoc
    ds = os.path.join(tmp, "list.txt")
    open(ds, "w", encoding="utf-8").write("".join("file '%s'\n" % os.path.abspath(p).replace("\\", "/") for p in phan))
    gop = os.path.join(tmp, "cat.mp4")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", ds, "-c", "copy", gop], check=True)
    dai = tong / fps
    af = "atrim=start=%.3f:duration=%.3f,asetpts=PTS-STARTPTS,afade=t=out:st=%.3f:d=%.3f,volume=0.9" % (pha, dai, dai - tat_dan, tat_dan)
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", gop, "-i", nhac, "-filter_complex",
                    "[0:v]fade=t=out:st=%.3f:d=%.3f,format=yuv420p[v];[1:a]%s[a]" % (dai - tat_dan, tat_dan, af),
                    "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-crf", "17", "-preset", "medium", "-r", str(fps),
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart",
                    "-t", "%.3f" % dai, ra], check=True)
    cham = os.path.splitext(ra)[0] + "-cham4x.mp4"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", ra, "-an", "-vf", "setpts=4*PTS,fps=30", "-c:v", "libx264",
                    "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p", cham], check=True)
    print("xong: %d cảnh, %d khung, %.2f s -> %s" % (len(canh), tong, dai, ra))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
