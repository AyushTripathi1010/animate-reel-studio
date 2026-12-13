# Reel Studio

## One time
    bash setup.sh
Listen to voices/. To change one, edit VOICES in make_voices.py and run: svara-env/bin/python make_voices.py

## Each episode
    ./make.sh part1
Record each line when asked. Conversion and video rendering run automatically.
Redo some lines:  ./make.sh part1 --redo 02 05
Video: videos/part1.mp4

## New episode
Add two files: episodes/part2.txt and renderers/part2.py
