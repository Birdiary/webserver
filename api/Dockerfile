# base image (Python 3.11: newest version tensorflow 2.15 supports)
FROM python:3.11-bookworm

# ffmpeg for video conversion (replaces gpac/MP4Box, gone from Debian); libgl1/libglib2.0-0 for opencv-python
RUN apt-get update && \
    apt-get -y install --no-install-recommends ffmpeg libgl1 libglib2.0-0 && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

# set working directory
WORKDIR /usr/src/app

# add and install requirements (all pins incl. tensorflow live in requirements.txt)
COPY ./requirements.txt /usr/src/app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Pre-download the NSFW moderation model weights so the worker never depends
# on network access at runtime.
RUN python -c "import opennsfw2 as n2; n2.make_open_nsfw_model()"

# add app
COPY . /usr/src/app

# run server
CMD gunicorn -b 0.0.0.0:5000 api:app
