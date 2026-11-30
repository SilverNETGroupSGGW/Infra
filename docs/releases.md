# Releases

How an app calls [`flutter-release.yml`](../.github/workflows/flutter-release.yml)
and, to redeploy the web app by hand,
[`flutter-web-hosting.yml`](../.github/workflows/flutter-web-hosting.yml).

`.github/workflows/release.yml` in the app (Infra's App Store publisher only
takes requests from a workflow with this file name):

```yaml
name: Release
run-name: >-
  ${{ github.event_name == 'workflow_dispatch'
  && format('Publish {0} to {1} ({2})', github.ref_name, inputs.track, inputs.platforms)
  || format('Release {0} ({1})', github.ref_name, github.event.action) }}

on:
  release:
    # published: build a pre-release; released: build a release, or promote a
    # pre-release that was turned into one.
    types: [published, released]
  # Publishes a release's store builds again without building; run it from the
  # release's tag.
  workflow_dispatch:
    inputs:
      track:
        description: Store track; beta is open testing
        type: choice
        options: [beta, production]
      platforms:
        type: choice
        options: [all, android, ios]

permissions: {}

# Nothing from the Actions cache reaches a signed build.
cache-mode: none

concurrency:
  group: release-${{ github.ref_name }}
  cancel-in-progress: false
  # Wait in line instead of replacing a waiting run (e.g. a promotion).
  queue: max

jobs:
  release:
    # Required even without web hosting or Google Play: GitHub checks what the
    # called jobs ask for when the run starts. Each job gets no more than it
    # needs.
    permissions:
      contents: write # attach the builds to the release
      id-token: write # Google Play and Firebase Hosting (Workload Identity Federation), and Pages
      pages: write # publish the web app
    uses: SilverNETGroupSGGW/Infra/.github/workflows/flutter-release.yml@<commit-sha> # v3.0.0
    # Store IDs come from apps.yaml in Infra
    with:
      app-dir: app
      web-hosting: pages # or firebase; leave out for none
      publish-track: ${{ inputs.track }}
      publish-platforms: ${{ inputs.platforms }}
    secrets:
      ANDROID_KEYSTORE_BASE64: ${{ secrets.ANDROID_KEYSTORE_BASE64 }}
      ANDROID_KEY_ALIAS: ${{ secrets.ANDROID_KEY_ALIAS }}
      ANDROID_KEY_PASSWORD: ${{ secrets.ANDROID_KEY_PASSWORD }}
      ANDROID_STORE_PASSWORD: ${{ secrets.ANDROID_STORE_PASSWORD }}
      # Optional: variables of the build tasks, e.g. for --dart-define
      BUILD_ENV: |
        API_URL=${{ secrets.API_URL }}
```

Pass the secrets one by one rather than with `secrets: inherit`, so the
workflow only gets what it uses.

| Secret | |
| --- | --- |
| `ANDROID_KEYSTORE_BASE64` | The upload keystore, `base64 -w0 key.jks` |
| `ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASSWORD`, `ANDROID_STORE_PASSWORD` | The upload key's alias and passwords; the Android build reads them as `KEY_ALIAS`, `KEY_PASSWORD`, `STORE_PASSWORD` |
| `BUILD_ENV` | Optional variables of the build tasks ([below](#build-secrets)) |

| Input | Default | |
| --- | --- | --- |
| `app-dir` | `.` | Directory of the Flutter app |
| `artifact-prefix` | repository name | File name prefix of the release assets: `<prefix>-<tag>.aab`, `<prefix>-<tag>-web.zip`, ... |
| `android-keystore-path` | `android/app/key.jks` | Where the build reads the upload keystore, relative to `app-dir` |
| `play-beta-track` | `beta` | API name of the open testing track; Google names it `beta`, and custom names such as `openBeta` are closed testing tracks |
| `publish-track`, `publish-platforms` | | Manual runs: where to publish the release's builds (below) |
| `play-notes-language` | `en-US` | Language of the Google Play release notes; one of the store listing's languages |
| `web-hosting` | | `pages` (GitHub Pages) or `firebase` (Firebase Hosting); empty for none ([Web hosting](#web-hosting)) |
| `environment` | | Environment of the jobs that use signing or store credentials, e.g. one with required reviewers |
| `build-tools` | `flutter,java` | mise tools the Android and web builds install |
| `macos-runner`, `xcode-version`, `mise-version` | `macos-26`, `26.6`, newest release | Runner and Xcode of the iOS archive only; Infra picks its own for the upload |

The workflow reads one repository (or organization) variable of the app:
`APP_STORE_USES_NON_EXEMPT_ENCRYPTION`, the optional export compliance answer,
`false` or `true` ([setup](stores.md#app-store-connect)).

The store IDs come from the app's entry in [`apps.yaml`](apps.md), read at
the Infra commit the caller pins; the run looks the app up by its repository
ID. Google Play runs when that entry has `play`, the iOS archive and the App
Store request when it has `app_store`. An app without an entry still gets its
builds attached to the release, but no store publishing and a warning: add
the entry in Infra and pin a newer commit. Missing signing secrets fail the
run before anything is built; with `environment`, the jobs that use the
secrets check them. `web-hosting: firebase` takes the Firebase project from
the same entry. A run with an unknown `web-hosting` value, or with `firebase`
but no project, fails before anything is built.

## How a release flows

- **Version:** the tag is the version: `X.Y.Z`, or `X.Y.Z-<label>.N` such as
  `1.2.0-beta.3` or `1.2.0-rc2`, with or without a leading `v`. The label is
  free text; the tag never picks the testers. The builds get `X.Y.Z` as their
  version name and the build number (Android `versionCode`, iOS
  `CFBundleVersion`) `X·1000000 + Y·10000 + Z·100 + N`, where a release counts
  as `N` = 99: every new version or pre-release gets a higher number, and a
  release sorts after its pre-releases. `X` goes up to 2099, `Y` and `Z` up to
  99 and `N` from 1 to 98, and the pre-releases of a version need different
  numbers across all labels (`beta.1`, `beta.2`, `rc.3`); the run checks the
  version's other tags before building, and refuses a pre-release once the
  version has a tag without a label (`1.2.0`). The version in `pubspec.yaml` is
  only used by local builds.
- **Beta:** publish a GitHub release with "Set as a pre-release" ticked. The
  workflow builds signed per-ABI APKs, an App Bundle and the web app and
  attaches them to the release. Google Play gets the bundle on the open
  testing track, TestFlight gets the iOS build in a group with a public link
  and sends it to Beta App Review (the link is in the summary of Infra's App
  Store run), and the web hosting serves it under `/beta/`. A Play tester
  gets the highest build number among the tracks they joined, production
  included.
- **Production:** publish a release without ticking "Set as a pre-release".
  Google Play gets it on the production track, App Review gets the iOS build
  (released once approved), and the web hosting serves it at the site root.
  An earlier version still waiting for App Review is withdrawn and replaced,
  as Google Play does; one that App Review has started stops the run. A
  production release older than the version a store already has stops that
  store's job.
- **iOS:** a build archives the app, signed ad hoc. Each run that publishes
  to iOS leaves an `app-store-request` artifact: build or promote, tag,
  version and build number. Infra's
  [`app-store.yml`](../.github/workflows/app-store.yml) looks for requests
  every 10 minutes, so its run starts 10 to 15 minutes later. It takes the
  bundle and Apple ID from `apps.yaml` on Infra `main` and checks that the
  archive is that bundle at that version. Then it signs the archive for
  distribution, uploads it and does the TestFlight or App Review step. The
  app's "App Store (Infra)" job links that run in its summary and ends with
  its result. An Infra admin re-runs a failed Infra run; "Re-run failed jobs"
  in the app then picks up the new result. The finder only looks at release
  runs from the last three days: a request from an older run, for example
  one re-run later, is never found, and the app's job fails after 45 minutes.
  An Infra admin then runs App Store by hand (Actions → App Store → Run
  workflow) with the app's repository and the run's ID.
- **Closed and internal tests** are not automated: upload the builds attached
  to a release in Play Console and App Store Connect.
- **Promotion:** untick "Set as a pre-release" on a tested pre-release. The
  same Play build moves to production, the same TestFlight build goes to App
  Review, and the web hosting serves it at the root without the BETA badge;
  nothing is rebuilt. The store jobs check again that the release is still a
  release before changing anything. The release's title and build files lose
  the pre-release label (`App 1.2.0 beta 3` becomes `App 1.2.0`); the tag
  keeps it.
- **Publishing again:** run the release workflow by hand from the release's
  tag ("Use workflow from", or
  `gh workflow run release.yml --ref v1.2.0-beta.3 -f track=production`). The
  builds that the release's run uploaded go to `production` (App Review on
  iOS) or the open testing track (the public TestFlight beta) without being
  rebuilt. `platforms` limits it to `android` or `ios`. The web hosting is
  not changed.
- **Draft Play app:** until the app's first release is published in Play
  Console, Google Play takes only drafts. The Google Play job saves the beta,
  the production release, a promotion or a release published again as a draft
  on its track and warns in the run summary that the app "is still a draft
  app". Publish it in Play Console ([Store setup](stores.md#google-play));
  later releases go out on their own. The App Store, the GitHub release and
  the web hosting are not affected.
- **Release notes:** the release description becomes the store release notes
  (Google Play: up to 500 characters; App Store: "What's New" in every
  language).
- **Re-runs:** "Re-run failed jobs" continues where a run stopped: an uploaded
  bundle is not uploaded again. Re-running Infra's run completes an
  unfinished App Store submission (above). "Re-run all jobs" on a pre-release
  whose builds are attached stops at once, since the stores refuse a build
  number twice.

Don't enable immutable releases in the app repositories: the builds are
attached after the release is published.

## Build secrets

`BUILD_ENV` holds `NAME=value` lines that the caller composes from its own
secrets, as in the example above. The release workflow sets them as
environment variables of `build:apk`, `build:appbundle` and `build:web`, and
of nothing else.

- **Format:** one variable per line; the value is everything after the first
  `=`, quotes included. Blank lines are skipped. Names are letters, digits and
  `_`, not starting with a digit, and a value must fit on one line. A value
  that spans lines can split silently into two variables when a later line
  looks like `NAME=value`; encode such a value, e.g. with base64.
- **Refused names:** the ones the workflow or the runner sets: `PATH`, `HOME`,
  `KEY_ALIAS`, `KEY_PASSWORD`, `STORE_PASSWORD`, `CHANNEL`, `BUILD_ENV` and
  anything starting with `GITHUB_`, `RUNNER_`, `ACTIONS_` or `MISE_`. A
  malformed line fails the build, and the error names only its line number.
- **Masking:** each non-empty value is masked in the log, so a short or common
  value blanks out matching text everywhere in it. Use the secret for secrets.
- **Where it comes from:** compose `BUILD_ENV` from repository or
  organization secrets. An environment secret named `BUILD_ENV` would replace
  it in the Android job only, since the web job runs without the environment.
- **Not passed:** CI (`flutter-ci.yml`) and the iOS archive, which runs
  `flutter build ios --config-only` itself rather than a mise task, get none
  of these variables. A release run of an app with an iOS build warns about
  it when `BUILD_ENV` is set.
- **Public values:** values passed to `--dart-define` end up in the builds
  attached to the release and in the web app, so anyone with a build can read
  them.

## Security

- `cache-mode: none`: nothing from the Actions cache, which other workflows
  can write, reaches a signed build.
- Only the `publish` and `rename` jobs can write to the repository, and they
  run no build code. The upload key is only in the Android job.
- [Build secrets](#build-secrets) reach only the build commands of the
  Android and web jobs, not their other steps.
- The App Store Connect key never reaches an app repository: only Infra's
  `app-store` environment holds it. Infra takes the bundle and Apple ID from
  `apps.yaml` on its `main` branch, never from the request, and checks that
  the request comes from the app's own `release.yml` run on the release's
  tag, at the tag's commit.
- Google Play and Firebase Hosting use Workload Identity Federation: no
  Google key is stored. One shared provider accepts only tokens from
  `flutter-release.yml` and `flutter-web-hosting.yml` in the organization's
  tag runs. Each repository can use only its own account,
  `app-<repository ID>@silvernet-infra.iam.gserviceaccount.com`. Play lets
  that account release only the package of its `apps.yaml` entry, and it can
  deploy only to the Firebase project an admin granted it
  ([Apps](apps.md#firebase-hosting)). The Firebase job runs firebase-tools,
  pinned to an exact version from npm, signed in as that same account. Its
  npm dependencies are not pinned: `npx` resolves them fresh on each run, so
  a compromised release of firebase-tools or of any of its dependencies could
  also publish to Play. A separate
  provider for `flutter-web-hosting.yml` with a Hosting-only account would
  close that gap. The `apps.yaml` lookup enforces none of this: a caller that
  pins another Infra commit still gets only its own account.
- Infra deploys Firebase Hosting with a generated `firebase.json`: only the
  web build, with SPA rewrites. It deploys no functions, rules or headers.
- Set `environment` to an environment with required reviewers to approve
  releases: the Android, Google Play and App Store request jobs each wait for
  an approval when they start. Release runs deploy from their tag, so allow
  the release tags in the environment's deployment branches and tags (for
  example the tag rule `*`). Environment secrets only reach jobs that name the
  environment, under the names this workflow reads
  (`ANDROID_KEYSTORE_BASE64`, ...), whatever the caller passes. Infra checks
  none of these approvals, and the shared Google provider does not check the
  environment: someone who can push a tag and edit `release.yml` can skip
  them for their own app.

## Moving to v3

v3 replaces the `pages` input with `web-hosting` and adds build variables. In
the app's `release.yml`:

1. Pin v3.0.0.
2. Replace `pages: true` with `web-hosting: pages`, and delete `pages: false`.
   The call fails on the old input.
3. For Firebase Hosting: an admin adds `firebase.project` to the app's
   `apps.yaml` entry and grants the account
   ([Apps](apps.md#firebase-hosting)). The app then sets
   `web-hosting: firebase`.
4. A manual Pages workflow switches from `flutter-pages.yml` to
   `flutter-web-hosting.yml` and adds `with: hosting: pages`
   ([Redeploying by hand](#redeploying-by-hand)).
5. Optional: pass the `BUILD_ENV` secret when the builds need variables
   ([Build secrets](#build-secrets)). The build tasks must still build without
   them ([task contract](task-contract.md)).

## Moving to v2

v2 takes the store IDs from `apps.yaml` and publishes iOS from Infra. In the
app's `release.yml`:

1. Make sure the app has an entry in [`apps.yaml`](apps.md), then pin v2.0.0.
2. Remove the inputs `android-package`, `bundle-id` and `apple-app-id` (the
   call fails on unknown inputs) and the `APP_STORE_CONNECT_KEY` secret.
3. Keystore secrets under older names are mapped in `secrets:`, for example
   `ANDROID_KEYSTORE_BASE64: ${{ secrets.ANDROID_JKS_BASE64 }}`.

The variables `GOOGLE_WORKLOAD_IDENTITY_PROVIDER`,
`GOOGLE_PLAY_SERVICE_ACCOUNT`, `APP_STORE_CONNECT_KEY_ID`,
`APP_STORE_CONNECT_ISSUER_ID` and `APPLE_TEAM_ID` and the
`APP_STORE_CONNECT_KEY` secret are no longer read; delete them once a release
went through. `APP_STORE_USES_NON_EXEMPT_ENCRYPTION` stays.

## Web hosting

The release workflow deploys the web builds itself: the newest release at the
site root, and the newest build of any kind (usually a beta) under `/beta/`.

| | GitHub Pages (`pages`) | Firebase Hosting (`firebase`) |
| --- | --- | --- |
| Repositories | Public only on GitHub Free | Public and private |
| Free limits | 1 GB site, about 100 GB a month (soft limits) | 10 GB stored, about 10 GB a month transferred (360 MB a day) |
| Over the limit | Never billed | Spark plan: served no more; Blaze plan: billed, about $0.15 per GB transferred |
| Address | `<owner>.github.io/<repo>/` | `<project>.web.app` |
| Setup | Enable Pages, allow the release tags | An admin adds the project to `apps.yaml` and grants the app's account |

Use Pages for public repositories and Firebase for private ones.

### GitHub Pages

Enable Pages with "Source: GitHub Actions". Release runs deploy from their
tag, so allow the release tags in the `github-pages` environment:

```sh
gh api -X POST -f name='*' -f type=tag \
  repos/{owner}/{repo}/environments/github-pages/deployment-branch-policies
```

With `web-hosting: pages` and Pages turned off, the run warns and deploys
nothing.

### Firebase Hosting

The release deploys to the default site of the Firebase project in the app's
`apps.yaml` entry, with a `firebase.json` that Infra generates: the web build
and SPA rewrites, without the app's headers, functions or rules. An app that
needs those keeps its own Firebase workflow and leaves `web-hosting` empty.
The setup is in [Apps](apps.md#firebase-hosting).

- Firebase keeps each deploy as a version, and stored versions count toward
  the 10 GB. Set Hosting → "Release storage settings" to keep a few, for
  example 10.
- A deploy replaces what the default site serves. Firebase's reserved `/__/`
  paths keep working.

### Redeploying by hand

Add `.github/workflows/web-hosting.yml` to the app:

```yaml
name: Deploy the web app

on:
  workflow_dispatch:

permissions: {}

jobs:
  web-hosting:
    permissions:
      contents: read # read the releases and their web builds
      pages: write # publish the site
      id-token: write # the Pages deployment or the Firebase sign-in (OIDC)
    uses: SilverNETGroupSGGW/Infra/.github/workflows/flutter-web-hosting.yml@<commit-sha> # v3.0.0
    with:
      hosting: pages # or firebase
```

For Firebase, run it from a release's tag ("Use workflow from", or
`gh workflow run web-hosting.yml --ref v1.2.0`), since Google accepts no other
ref. The tag's commit must contain this file.
