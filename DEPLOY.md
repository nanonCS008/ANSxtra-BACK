# Deploy backend to Cloud Run (e.g. with Firebase)

Applications are stored in **Google Cloud Storage** when `GCS_APPLICATIONS_BUCKET` is set; otherwise the app uses a local file (fine for local dev only).

## 1. Create a GCS bucket

```bash
gcloud storage buckets create gs://YOUR-PROJECT-APPLICATIONS --location=YOUR_REGION
```

Or in Cloud Console: Storage → Create bucket. Note the bucket name.

## 2. Cloud Run service account

Cloud Run uses a service account. Give it access to the bucket:

- IAM → find the Cloud Run service account (e.g. `PROJECT_NUMBER-compute@developer.gserviceaccount.com`)
- Add role **Storage Object Admin** (or **Storage Object Creator** + **Storage Object Viewer**) on the bucket

Or with gcloud (replace BUCKET and SA_EMAIL):

```bash
gcloud storage buckets add-iam-policy-binding gs://BUCKET \
  --member="serviceAccount:SA_EMAIL" \
  --role="roles/storage.objectAdmin"
```

## 3. Deploy to Cloud Run

From the **backend** folder:

```bash
gcloud run deploy clubs-backend \
  --source . \
  --region YOUR_REGION \
  --allow-unauthenticated \
  --set-env-vars "GCS_APPLICATIONS_BUCKET=YOUR_BUCKET_NAME"
```

Or build and push a container yourself, then deploy the image. Cloud Run will set `PORT`; the app listens on `0.0.0.0` and uses that port.

## 4. CORS

Set `CORS_ORIGINS` in Cloud Run to your frontend URL(s), comma-separated (e.g. `https://your-app.web.app,http://localhost:3000`). Default is `http://localhost:3000`.

## 5. Firebase

Firebase Hosting is for the **frontend**. Point your frontend’s API base URL to the Cloud Run URL (e.g. `https://clubs-backend-xxxxx.run.app`). The backend runs on Cloud Run; no extra Firebase config needed for it.
