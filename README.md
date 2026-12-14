# Birdiary - webserver 

## Information
Nowadays, more species are threatened with extinction than ever before in the human era.
Especially breeding birds are considered endangered. 
At the same time, it is difficult to obtain sufficient data not only to raise awareness for this situation, but also to gain a better understanding and to develop potential countermeasures.
The Birdiary project demonstrates how a citizen science based biodiversity monitoring for birds, using an automated and easy-to-use multi-sensor feeder, can look like. 
A smart bird feeder including an environmental sensor, a microphone, as well as a balance and a camera in a wooden case which identifies the type of visiting birds using AI and publishes the recognized species, including all further collected data on an open access website. 
The station can be reproduced by anyone at an affordable price in a Do-It-Yourself format, making citizens a key contributor to biodiversity monitoring.

This repository contains the code to run the webserver. 
All the collected data is send by a feeder which is based on this [repository](https://github.com/Birdiary/station). 
The repositories are currently still under development, the code for the operation of the feeder as well as for the web server are continuously updated. 
A corresponding manual for the operation of the system including open source instructions for building the feeder is available online: [Birdiary Manual](https://docs.google.com/document/d/1ItowLull5JF3irzGtbR-fCmgelG3B7DSaU1prOeQXA4/). 

Birdiary is a project which was launched by a group of students at the Institute for Geoinformatics at the University of Münster. 
If you got any questions contact us via: [info@wiediversistmeingarten.org](mailto:info@wiediversistmeingarten.org).

Any further information you can find via: [birdiary.de](https://www.wiediversistmeingarten.org/). 

## Installation
To run the platform you first have to install docker, which then installs all further needed packages and programs. After the installation you can clone and run the platform in development or production environment.

### Docker

 * Install Docker Desktop: https://docs.docker.com/desktop/#download-and-install

Linux Users can also use the Installation of a seperate docker engine and compose installation:
 * Install docker engine: https://docs.docker.com/engine/install/
 * Install docker-compose: https://docs.docker.com/compose/install/

### Git

 * Install Git: https://git-scm.com/downloads

### Clone Project 
```bash
git clone https://github.com/Birdiary/webserver.git
cd webserver
```

### Development environment with docker-compose

This project contains one `docker-compose` configuration (file `docker-compose-dev.yml`) to run all microservices & databases, and mount the client application directly from the source directory `client`.
If you see an error related to the MongoDB or HTTP request timeouts during the first "up", abort the execution, then try again.

```bash
docker-compose --file docker-compose-dev.yml up
```

The platform is available at [http://localhost:8080](http://localhost:8080) and the API at `http://localhost:8080/api`.

### Production environment with docker-compose

This project has another docker-compose configuration for the deployment of a production build (file `docker-compose.yml`).
This configuration has no `ui` container. Instead the webserver container creates a static production build with the command [`npm run build`](https://vite.dev/guide/build) using a [multi-stage docker file](https://docs.docker.com/develop/develop-images/multistage-build/) (file `nginx/Dockerfile`, building `nginx/data_visualization_next`) which is then served through nginx.

To start the platform with the production build:

```bash

docker-compose up 

# force rebuild of images
docker-compose up --build
```

### Statistics cache behavior

Statistics are split into two paths:

- **Manual full recomputation** (heavy): rebuilds full station + global statistics and prewarms configured range caches.
- **Realtime cache refresh** (lightweight): range statistics are refreshed independently from full recomputation, and movement/validation/environment/feed writes trigger refreshes for matching cached ranges.

Configure behavior with environment variables in `server.env`:

- `RANGE_STATS_CACHE_MINUTES=30`
- `RANGE_STATS_REFRESH_MATCH_LIMIT=200`

The endpoint `/api/statistics/<station_id>/range` is cache-first: it always serves cache when present and queues an async range refresh when stale.

### Movement API filtering & pagination (UI performance)

The movement endpoint supports server-side filtering/pagination so the UI can avoid loading full movement histories:

`GET /api/movement/<station_id>`

- `movements=<N>`: limit number of returned movements
- `offset=<N>`: skip first N matching movements
- `species=<latin_name>`: filter by species (UI uses `_` as space replacement). Matches **any** detection in the movement, not just the first.
- `undetected=true`: filter for movements with no bird detected (detection latinName = "None")
- `validation=<latin_name_or_None>`: filter by validated species name (for example `validation=None` or `validation=Parus_major`)
- `validated_birds=true`: only movements with at least one user validation naming a bird species (excludes `None`/`human` validations)
- `date=YYYY-MM-DD`: single-day filter
- `days=<N>`: rolling date window including today (for example `days=2`)
- `from=YYYY-MM-DD&to=YYYY-MM-DD`: explicit date range (inclusive by date)

Date filter precedence in the backend:

1. `from`/`to`
2. `days`
3. `date`

Examples:

- `/api/movement/<station_id>?movements=50&offset=100`
- `/api/movement/<station_id>?species=Parus_major&days=7&movements=30`
- `/api/movement/<station_id>?from=2026-07-01&to=2026-07-07&movements=100`
- `/api/movement/<station_id>?from=2026-07-01&undetected=true` — all undetected birds since July 1
- `/api/movement/<station_id>?validation=None&days=7` — movements validated as "None" in the last 7 days
- `/api/movement/<station_id>?validation=Parus_major` — movements validated as Great Tit

For paged station loading, `GET /api/station/<station_id>` also supports:

- `movements=<N>`
- `movementsOffset=<N>`

and returns `movementsMeta` (`limit`, `offset`, `returned`, `total`, `hasMore`) used by the UI "load more" workflow.

### Content moderation (NSFW filtering)

Uploaded videos/images are scored for NSFW content with a local model (`opennsfw2`, no network calls at runtime) as part of the existing `videoAnalysis`/`videoAnalysisImage` background jobs — no new queue required. A movement whose highest-scoring sampled frame is at or above `NSFW_REVIEW_THRESHOLD` is set to `moderation.status = "pending_review"` and hidden from all public read endpoints (`GET /api/station/<id>`, `GET /api/movement/<id>`, `GET /api/movement/<id>/<mov_id>`, `GET /api/movement`) until an admin reviews it; admins, the station owner, and requests authenticated with the station's or global API key still see it. Admins configured via `ADMIN_EMAILS` get an email alert when something is flagged.

Any viewer can also report a movement manually: `POST /api/movement/<station_id>/<movement_id>/report` — this sets the same `pending_review` status regardless of the automatic score, as a catch-all for content the model doesn't recognize (e.g. violence).

Admin review:

- `GET /api/admin/moderation` — list all movements currently `pending_review`, across all stations.
- `POST /api/admin/moderation/<station_id>/<movement_id>` with body `{"decision": "approved"|"rejected"}` — `approved` clears the movement back to normal visibility, `rejected` keeps it permanently hidden from public endpoints (the file itself is not deleted).

Configure in `server.env`:

- `NSFW_REVIEW_THRESHOLD=0.9` (default) — frame NSFW probability (0-1) at or above which a movement is auto-flagged.

## How to Contribute
Thank you for considering contributing to Birdiary. Birdiary is an open source project, and we love to receive contributions from our community — you!
There are many ways to contribute, from writing tutorials or blog posts, improving the documentation, submitting bug reports and feature requests or writing code which can be incorporated into Birdiary itself.
We use GitHub to host code, to track issues and feature requests, as well as accept pull requests.
This Repository comprises the code and issues for the webserver. Which means, if you want to contribute to the website wiediversistmeingarten.org or to our API, please contribute here. Whereas when you want to contribute to the station, please use the Birdiary [station](https://github.com/Birdiary/station). 

### Reporting Bugs
If you find a security vulnerability, do NOT open an issue. Email info@wiediversistmeingarten.org instead.
 
If you encounter a bug, check if the bug has already been reported as [issue](https://github.com/Birdiary/webserver/issues). If the bug has not been reported, you can open a [new issue](https://github.com/Birdiary/webserver/issues/new) to report the bug, please add the label "bug".
 
When filing an issue, make sure to answer these four questions:
> 1. Which hardware components (e.g. microcontroller, sensors) are you using?
> 2. Which software components (e.g. IDE, libraries, packages) are you using?
> 3. What did you do?
> 4. What did you expect to see?
> 5. What did you see instead?
 
### Suggest Feature
If you wish a special feature, feel free to add it as new [issue](https://github.com/Birdiary/webserver/issues/new). Here, please add the label "enhancement". We appreciate any suggestions.

### Code Contributions
Besides reporting bugs or suggesting features, we really appreciate code contributions. We suggest contributing through forking and pull-requests. A guideline how to fork a project and create a pull request can be found in the [Contribution to Projects Guidelines](https://docs.github.com/en/get-started/quickstart/contributing-to-projects). 

### Validating an Issue and Pull Requests
You can also contribute by merging a pull request into your local copy of the project and testing the changes. Add the outcome of your testing in a comment on the pull request.
Further, you can validate an issue or add additional context to an existing issue.
