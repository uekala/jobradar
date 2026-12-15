"""Der echte Dienst; nur das Feld soon (nutzt Ladecockpit) kommt dazu."""
import sys; sys.path.insert(0, "jobradar")
import uvicorn
from app import main, notices
echt = notices.pull
main.notices.pull = lambda db, after, now=None: {**echt(db, after, now), "soon": 60 if after == 0 else 0}
uvicorn.run(main.app, host="0.0.0.0", port=8099)
