# base image
FROM python:3.9.15

# install netcat
RUN apt-get update && \
		apt-get -y install netcat && \
		apt-get -y install gpac && \
		apt-get -y install ffmpeg && \
        apt-get install -y python3-opencv && \
		apt-get clean

COPY ./requirements.txt /usr/src/app/requirements.txt


# set working directory
WORKDIR /usr/src/app

# add and install requirements
RUN pip install -r requirements.txt
RUN pip install tensorflow==2.15.0.post1
RUN pip install opencv-python==4.5.5.64
RUN pip install pyOpenSSL==23.2.0

# Installed after tensorflow is pinned above so pip's resolver sees the
# already-installed tensorflow satisfies opennsfw2's "tensorflow>=2.0.0" and
# doesn't try to pull a newer, incompatible version.
RUN pip install opennsfw2==0.10.2

# Pre-download the NSFW moderation model weights so the worker never depends
# on network access at runtime.
RUN python -c "import opennsfw2 as n2; n2.make_open_nsfw_model()"

# add app
COPY . /usr/src/app

# run server
CMD gunicorn -b 0.0.0.0:5000 api:app