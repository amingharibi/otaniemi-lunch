# Free Website Deployment Guide (Share with Friends)

You can host **Otaniemi Lunch Menu Board** for **$0/month** in 3 ways:

---

## Option 1 — Instant 30-Second Free Link (Netlify Drop)
No coding or GitHub setup required:
1. Run `build_static.py` (already built in `./dist/`).
2. Open **https://app.netlify.com/drop** in your browser.
3. Drag and drop the **`dist/`** folder onto the page.
4. Netlify gives you a public `https://....netlify.app` link you can immediately share with your friend.

*(To update next week's menu on Netlify Drop, run `build_static.py` again and drag `dist/` again — or use Option 2 below for automatic weekday updates!)*

---

## Option 2 — Automatic Daily Updating Free Website (GitHub Pages) — Recommended
GitHub Pages hosts it for free forever, and the included GitHub Actions workflow (`.github/workflows/deploy-pages.yml`) automatically scrapes all 5 restaurants every weekday morning (`06:30 UTC`) and updates the site:
1. Create a free GitHub repository and push the contents of `otaniemi-lunch/` to the `main` branch:
   ```bash
   cd otaniemi-lunch
   git init
   git add .
   git commit -m "Initial Otaniemi Lunch Board"
   git branch -M main
   git remote add origin https://github.com/<YOUR_USERNAME>/otaniemi-lunch.git
   git push -u origin main
   ```
2. In your GitHub repo, go to **Settings → Pages → Build and deployment → Source** and select **GitHub Actions**.
3. Go to **Actions → Deploy Otaniemi Lunch Board to GitHub Pages → Run workflow** (or wait 1 minute after pushing).
4. Share your live link: `https://<YOUR_USERNAME>.github.io/otaniemi-lunch/`.

---

## Option 3 — Live Python Server on Render (Free Tier)
If you want the **Refresh Live Menus** button to scrape restaurants on-demand in real time:
1. Push `otaniemi-lunch/` to a GitHub repository.
2. Go to **https://render.com**, sign in with GitHub, click **New → Blueprint**, and select your repo (`render.yaml` is already included).
3. Render deploys `server.py` on its free tier and gives you a public `https://otaniemi-lunch-board.onrender.com` URL.
*(Note: Render's free tier sleeps after 15 minutes of inactivity and takes ~30 seconds to wake up on the first visit, whereas GitHub Pages loads instantaneously.)*
