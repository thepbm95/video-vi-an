#!/usr/bin/env python3
"""Thử nghiệm (chưa vào studio): hoà tan dài so với hoà tan ngắn.

Ghép vài clip liền mạch (cùng sản phẩm hoặc cùng không gian, cùng tông màu) hai lần: một bản hoà tan
ngắn (mặc định 0,3 s) và một bản hoà tan dài (mặc định 1,1 s; cảnh sau hiện dần, đè lên khoảng 1/3
cảnh trước). Xuất kèm bản chậm 4 lần (không tiếng) để xem kỹ chỗ chuyển.

Ví dụ:
  python hoa-tan-dai.py --nguon ./clip --ra ./ra --nhac ./nhac.mp3 \
      --doan canh1.mov:1.2:3.4 --doan canh2.mov:4.4:3.2 --doan canh3.mov:11.0:2.6

  --doan TÊN_FILE:GIÂY_BẮT_ĐẦU:GIÂY_DÀI   (lặp lại cho từng cảnh; thứ tự là thứ tự ghép)
Cần: ffmpeg trên PATH (hoặc biến môi trường FFMPEG trỏ tới ffmpeg).
Gợi ý chọn cặp cảnh: hợp khi hai cảnh cùng đối tượng, cùng tông và cùng hướng máy; không hợp khi cảnh
trước là lửa hoặc chuyển động mạnh (hình chồng lên nhau thành bóng ma).
"""
import argparse
import os
import subprocess
import sys

FFMPEG = os.environ.get("FFMPEG", "ffmpeg")


def chay(args):
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        print("LỖI:", " ".join(args)[:300])
        print(r.stderr[-1500:])
        raise SystemExit(1)
    return r


def dung(ten, doan, nguon, nhac, ra, d_chuyen, rong, cao, fps):
    n = len(doan)
    args = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error"]
    for f, _s, _d in doan:
        args += ["-i", os.path.join(nguon, f)]
    if nhac:
        args += ["-stream_loop", "-1", "-i", nhac]
    phan = []
    for i, (_f, s, d) in enumerate(doan):
        phan.append(
            f"[{i}:v]trim=start={s}:duration={d},setpts=PTS-STARTPTS,fps={fps},"
            f"scale={rong}:{cao},setsar=1,format=yuv420p[v{i}]"
        )
    cur, dai = "v0", doan[0][2]
    for k in range(1, n):
        off = dai - d_chuyen
        phan.append(f"[{cur}][v{k}]xfade=transition=fade:duration={d_chuyen}:offset={off:.3f}[x{k}]")
        cur = f"x{k}"
        dai = dai + doan[k][2] - d_chuyen
    phan.append(f"[{cur}]format=yuv420p[vout]")
    mp4 = os.path.join(ra, ten + ".mp4")
    anh_xa = ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(fps),
              "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
    if nhac:
        phan.append(f"[{n}:a]atrim=0:{dai:.3f},asetpts=PTS-STARTPTS,afade=t=out:st={dai - 1.0:.3f}:d=1.0,volume=0.9[aout]")
        maps = ["-map", "[vout]", "-map", "[aout]", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    else:
        maps = ["-map", "[vout]", "-an"]
    args += ["-filter_complex", ";".join(phan)] + maps + ["-t", f"{dai:.3f}"] + anh_xa + ["-movflags", "+faststart", mp4]
    chay(args)
    cham = os.path.join(ra, ten + "-cham4x.mp4")
    chay([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", mp4,
          "-filter_complex", f"[0:v]setpts=4*PTS,fps={fps}[v]", "-map", "[v]", "-an"] + anh_xa +
         ["-movflags", "+faststart", cham])
    print("xong", ten, "dài %.3f s" % dai)
    return dai


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--nguon", default=".", help="thư mục chứa clip gốc (chỉ đọc)")
    ap.add_argument("--ra", default="ra", help="thư mục ghi video thử")
    ap.add_argument("--nhac", default=None, help="file nhạc (tuỳ chọn); không có thì xuất không tiếng")
    ap.add_argument("--doan", action="append", required=True, metavar="FILE:BẮT_ĐẦU:DÀI")
    ap.add_argument("--ngan", type=float, default=0.3, help="độ dài hoà tan ngắn (giây)")
    ap.add_argument("--dai", type=float, default=1.1, help="độ dài hoà tan dài (giây)")
    ap.add_argument("--rong", type=int, default=1080)
    ap.add_argument("--cao", type=int, default=1920)
    ap.add_argument("--fps", type=int, default=30)
    a = ap.parse_args()
    doan = []
    for x in a.doan:
        f, s, d = x.rsplit(":", 2)
        doan.append((f, float(s), float(d)))
    if len(doan) < 2:
        sys.exit("cần ít nhất 2 đoạn")
    if min(d for _f, _s, d in doan) < 2 * a.dai:
        print("CẢNH BÁO: có đoạn ngắn hơn 2 x độ dài hoà tan dài; hoà tan dài chỉ hợp cảnh đủ dài (>= 2 s)")
    os.makedirs(a.ra, exist_ok=True)
    dung("hoa-tan-ngan", doan, a.nguon, a.nhac, a.ra, a.ngan, a.rong, a.cao, a.fps)
    dung("hoa-tan-dai", doan, a.nguon, a.nhac, a.ra, a.dai, a.rong, a.cao, a.fps)


if __name__ == "__main__":
    main()
