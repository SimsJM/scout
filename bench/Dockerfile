# Spike image (build order step 2): does Camoufox work in Docker?
# Camoufox was renamed Camoucat in December 2026. Same project, new package name.
# It needs Playwright below 1.63.
FROM mcr.microsoft.com/playwright/python:v1.62.0-noble
# Installed as the user that runs it: the browser download writes into the package folder.
USER pwuser
WORKDIR /home/pwuser
RUN pip install --user --no-cache-dir --break-system-packages playwright==1.62.0 camoucat==0.5.12
RUN python3 -m camoucat fetch
COPY blocktest.py table.py bench/
ENTRYPOINT ["python3", "bench/blocktest.py"]
