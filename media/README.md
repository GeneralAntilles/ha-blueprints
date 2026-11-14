# Media

`automations.yaml`, deployed with `sleep/deploy.py push automations <id>`.

| id | Does |
|---|---|
| `media_resume_homepods_on_return` | Home Away on: remember HomePods playing or paused in the last 5 min. Home Away off within 60 min: `media_play` them (skips ones already playing; nothing while a bedroom is asleep). TVs excluded |

Tested 2026-11-14 (KitchenPod): `media_play` resumes at the same spot after the
Away scene pauses it, with the source phone off Wi-Fi, and after the HomePod
goes paused -> idle (exactly 8 min after a pause; the track is kept).

Known gaps:
- The list lives in the running automation; an HA restart while away drops it
  (nothing resumes).
- New HomePods must be added to the `homepods` list.
- Not tested past ~9 min paused; the 60-min cutoff bounds it.
