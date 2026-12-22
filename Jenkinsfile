pipeline {
    agent {
        label 'shopsphere-ci'
    }

    options {
        skipDefaultCheckout(true)
        timestamps()
        disableConcurrentBuilds()
        timeout(time: 26, unit: 'HOURS')
        buildDiscarder(
            logRotator(
                numToKeepStr: '20',
                artifactNumToKeepStr: '10'
            )
        )
    }

    environment {
        DOCKER_HOST = 'unix:///run/user/1006/docker.sock'
        XDG_RUNTIME_DIR = '/run/user/1006'

        CI_DOCKER = '/opt/shopsphere-ci/bin/docker'
        CI_DB_ENV_FILE = '/home/shopsphere-ci/.config/shopsphere/test.env'

        CI_IMAGE = "shopsphere-api:ci-${BUILD_NUMBER}"
        CI_CONTAINER = "shopsphere-ci-${BUILD_NUMBER}"
        CI_ARTIFACT_DIR = "artifacts/ci-build-${BUILD_NUMBER}"

        APP_HOST = '192.168.150.11'
        APP_USER = 'shopsphere-deploy'
        APP_KNOWN_HOSTS = '/home/shopsphere-ci/.ssh/shopsphere-app_known_hosts'
    }

    stages {

        stage('Checkout') {
            steps {
                checkout scm
                echo 'ShopSphere source checkout completed.'
            }
        }

        stage('Validate') {
            steps {
                sh(label: 'Validate source and CI configuration', script: '''#!/usr/bin/env bash
set -Eeuo pipefail

mkdir -p "$CI_ARTIFACT_DIR"

echo "========== ROOTLESS DOCKER =========="
"$CI_DOCKER" version

echo
echo "========== SOURCE REVISION =========="
git rev-parse HEAD | tee "$CI_ARTIFACT_DIR/source-commit.txt"

echo
echo "========== GIT WHITESPACE VALIDATION =========="
git diff --check

echo
echo "========== PYTHON SYNTAX VALIDATION =========="
python3 - <<'PY'
import ast
from pathlib import Path

files = (
    sorted(Path("app").rglob("*.py"))
    + sorted(Path("tests").rglob("*.py"))
)

if not files:
    raise SystemExit("No Python source files found.")

for path in files:
    ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    print(f"PASS: {path}")

print(f"Validated {len(files)} Python files.")
PY

echo
echo "========== TEST DATABASE ENVIRONMENT =========="

if [ ! -r "$CI_DB_ENV_FILE" ]; then
    echo "ERROR: CI database environment file is not readable."
    exit 1
fi

if [ "$(stat -c '%U' "$CI_DB_ENV_FILE")" != "shopsphere-ci" ]; then
    echo "ERROR: Unexpected CI environment file owner."
    exit 1
fi

if [ "$(stat -c '%a' "$CI_DB_ENV_FILE")" != "600" ]; then
    echo "ERROR: CI environment file must have mode 600."
    exit 1
fi

if ! grep -qx 'DB_NAME=shopsphere_test' "$CI_DB_ENV_FILE"; then
    echo "ERROR: CI database must be shopsphere_test."
    exit 1
fi

for key in DB_HOST DB_PORT DB_NAME DB_USER DB_PASSWORD; do
    if ! grep -Eq "^${key}=.+" "$CI_DB_ENV_FILE"; then
        echo "ERROR: Required database variable is missing: $key"
        exit 1
    fi
done

echo "PASS: Protected test database configuration."
echo "PASS: Test database target is shopsphere_test."

echo
echo "========== REQUIRED PROJECT FILES =========="

for file in \
    app/Dockerfile \
    app/main.py \
    app/db.py \
    app/requirements.txt \
    tests/test_api.py \
    tests/test_checkout.py
do
    test -s "$file"
    echo "PASS: $file"
done
''')
            }
        }

        stage('Build ShopSphere CI Image') {
            steps {
                sh(label: 'Build rootless ShopSphere image', script: '''#!/usr/bin/env bash
set -Eeuo pipefail

SOURCE_COMMIT="$(git rev-parse HEAD)"

"$CI_DOCKER" build \
    --tag "$CI_IMAGE" \
    --label "org.opencontainers.image.title=ShopSphere" \
    --label "org.opencontainers.image.revision=$SOURCE_COMMIT" \
    ./app

"$CI_DOCKER" image inspect \
    --format '{{.Id}}' \
    "$CI_IMAGE" \
    | tee "$CI_ARTIFACT_DIR/image-id.txt"
''')
            }
        }

        stage('Start Isolated CI Environment') {
            steps {
                sh(label: 'Start temporary CI container', script: '''#!/usr/bin/env bash
set -Eeuo pipefail

"$CI_DOCKER" run \
    --detach \
    --name "$CI_CONTAINER" \
    --env-file "$CI_DB_ENV_FILE" \
    --mount "type=bind,src=${WORKSPACE}/tests,dst=/tests,readonly" \
    "$CI_IMAGE"

ready=0

for attempt in $(seq 1 60); do
    if "$CI_DOCKER" exec "$CI_CONTAINER" \
        python -c \
        'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8000/ready", timeout=3)' \
        >/dev/null 2>&1
    then
        ready=1
        echo "PASS: ShopSphere API and test database are ready."
        break
    fi

    echo "Waiting for readiness ($attempt/60)..."
    sleep 2
done

if [ "$ready" -ne 1 ]; then
    "$CI_DOCKER" logs --tail 100 "$CI_CONTAINER" || true
    exit 1
fi
''')
            }
        }

        stage('Run API and Checkout Tests') {
            steps {
                sh(label: 'Run complete ShopSphere test suite', script: '''#!/usr/bin/env bash
set -Eeuo pipefail

"$CI_DOCKER" exec \
    -e SHOPSPHERE_TEST_URL=http://127.0.0.1:8000 \
    "$CI_CONTAINER" \
    python -m unittest discover \
        -s /tests \
        -p 'test_*.py' \
        -v \
    2>&1 | tee "$CI_ARTIFACT_DIR/test-output.log"

echo "PASS: Complete ShopSphere test suite passed."
''')
            }
        }

        stage('Archive Tested Image') {
            steps {
                sh(label: 'Save tested Docker image', script: '''#!/usr/bin/env bash
set -Eeuo pipefail

"$CI_DOCKER" save \
    --output "$CI_ARTIFACT_DIR/shopsphere-api-ci-${BUILD_NUMBER}.tar" \
    "$CI_IMAGE"

sha256sum \
    "$CI_ARTIFACT_DIR/shopsphere-api-ci-${BUILD_NUMBER}.tar" \
    | tee "$CI_ARTIFACT_DIR/image-archive.sha256"

ls -lh "$CI_ARTIFACT_DIR/shopsphere-api-ci-${BUILD_NUMBER}.tar"
''')
            }
        }

        stage('Verify Deployment Access') {
            steps {
                withCredentials([
                    sshUserPrivateKey(
                        credentialsId: 'shopsphere-app-deploy-key',
                        keyFileVariable: 'APP_SSH_KEY',
                        usernameVariable: 'APP_SSH_USER'
                    )
                ]) {
                    sh(label: 'Verify secure App VM access', script: '''#!/usr/bin/env bash
set -Eeuo pipefail

test "$APP_SSH_USER" = "$APP_USER"
test -r "$APP_KNOWN_HOSTS"

ssh \
    -i "$APP_SSH_KEY" \
    -o BatchMode=yes \
    -o IdentitiesOnly=yes \
    -o StrictHostKeyChecking=yes \
    -o "UserKnownHostsFile=$APP_KNOWN_HOSTS" \
    -o ConnectTimeout=5 \
    "$APP_USER@$APP_HOST" \
    'set -eu
     echo "Deployment account:"
     id
     echo "Docker access:"
     docker info --format "PASS"
     echo "Production environment file:"
     test -r /etc/shopsphere/production.env
     echo "PASS: Production environment file is readable."
     echo "PASS: Deployment access verified."'
''')
                }
            }
        }

        stage('Production Approval') {
            steps {
                script {
                    def sourceCommit = readFile(
                        "${env.CI_ARTIFACT_DIR}/source-commit.txt"
                    ).trim()

                    timeout(time: 24, unit: 'HOURS') {
                        input(
                            id: 'ShopSphereProductionApproval',
                            message: """ShopSphere production release approval

Build: ${env.BUILD_NUMBER}
Commit: ${sourceCommit}

All automated tests passed and the tested image has been archived.

Approve to deploy this exact image to the App VM.
Reject or allow the approval to time out to prevent deployment.""",
                            ok: 'Approve production deployment',
                            submitterParameter: 'APPROVED_BY'
                        )
                    }
                }
            }
        }

        stage('Deploy Approved Release') {
            steps {
                script {
                    def shortCommit = sh(
                        script: 'git rev-parse --short=12 HEAD',
                        returnStdout: true
                    ).trim()

                    env.RELEASE_TAG =
                        "release-${env.BUILD_NUMBER}-${shortCommit}"

                    env.TESTED_IMAGE_ID =
                        readFile("${env.CI_ARTIFACT_DIR}/image-id.txt").trim()

                    env.IMAGE_ARCHIVE =
                        "${env.CI_ARTIFACT_DIR}/shopsphere-api-ci-${env.BUILD_NUMBER}.tar"
                }

                withCredentials([
                    sshUserPrivateKey(
                        credentialsId: 'shopsphere-app-deploy-key',
                        keyFileVariable: 'APP_SSH_KEY',
                        usernameVariable: 'APP_SSH_USER'
                    )
                ]) {
                    sh(label: 'Transfer and deploy exact tested image', script: '''#!/usr/bin/env bash
set -Eeuo pipefail

test -s "$IMAGE_ARCHIVE"
test -n "$TESTED_IMAGE_ID"
test "$APP_SSH_USER" = "$APP_USER"

REMOTE_DIR="/home/shopsphere-deploy/releases/ci-${BUILD_NUMBER}"
ARCHIVE_NAME="shopsphere-api-ci-${BUILD_NUMBER}.tar"

SSH_OPTIONS=(
    -i "$APP_SSH_KEY"
    -o BatchMode=yes
    -o IdentitiesOnly=yes
    -o StrictHostKeyChecking=yes
    -o "UserKnownHostsFile=$APP_KNOWN_HOSTS"
    -o ConnectTimeout=10
)

echo "========== CREATE REMOTE RELEASE DIRECTORY =========="

ssh "${SSH_OPTIONS[@]}" \
    "$APP_USER@$APP_HOST" \
    "mkdir -p '$REMOTE_DIR' && chmod 700 '$REMOTE_DIR'"

echo
echo "========== TRANSFER TESTED IMAGE =========="

scp "${SSH_OPTIONS[@]}" \
    "$IMAGE_ARCHIVE" \
    "$APP_USER@$APP_HOST:$REMOTE_DIR/$ARCHIVE_NAME"

echo
echo "========== DEPLOY ON APP VM =========="

ssh "${SSH_OPTIONS[@]}" \
    "$APP_USER@$APP_HOST" \
    bash -s -- \
    "$BUILD_NUMBER" \
    "$RELEASE_TAG" \
    "$TESTED_IMAGE_ID" \
    "$CI_IMAGE" \
    "$REMOTE_DIR" \
    "$ARCHIVE_NAME" <<'REMOTE_SCRIPT'

set -Eeuo pipefail

BUILD_NUMBER="$1"
RELEASE_TAG="$2"
EXPECTED_IMAGE_ID="$3"
CI_IMAGE="$4"
REMOTE_DIR="$5"
ARCHIVE_NAME="$6"

RELEASE_IMAGE="shopsphere-api:${RELEASE_TAG}"
OLD_CONTAINER="shopsphere-api-previous-${BUILD_NUMBER}"

OLD_STOPPED=0
OLD_RENAMED=0
NEW_CREATED=0

rollback() {
    local rc=$?
    trap - EXIT

    if [ "$rc" -ne 0 ]; then
        echo "ERROR: Deployment failed. Starting rollback."

        if [ "$NEW_CREATED" -eq 1 ]; then
            docker rm -f shopsphere-api >/dev/null 2>&1 || true
        fi

        if [ "$OLD_RENAMED" -eq 1 ]; then
            if docker container inspect "$OLD_CONTAINER" >/dev/null 2>&1; then
                if ! docker container inspect shopsphere-api >/dev/null 2>&1; then
                    docker rename "$OLD_CONTAINER" shopsphere-api || true
                fi
            fi
        fi

        if [ "$OLD_STOPPED" -eq 1 ]; then
            docker start shopsphere-api || true
        fi

        echo "Rollback procedure completed. Check the container status."
    fi

    exit "$rc"
}

trap rollback EXIT

echo "========== CHECK PRODUCTION PRECONDITIONS =========="

test -r /etc/shopsphere/production.env

docker container inspect shopsphere-api >/dev/null

if docker container inspect "$OLD_CONTAINER" >/dev/null 2>&1; then
    echo "ERROR: Previous-container destination already exists."
    echo "Refusing to overwrite an existing container."
    exit 1
fi

echo
echo "========== LOAD ARCHIVED IMAGE =========="

cd "$REMOTE_DIR"
test -s "$ARCHIVE_NAME"

docker load --input "$ARCHIVE_NAME"

ACTUAL_IMAGE_ID="$(docker image inspect --format '{{.Id}}' "$CI_IMAGE")"

if [ "$ACTUAL_IMAGE_ID" != "$EXPECTED_IMAGE_ID" ]; then
    echo "ERROR: Transferred image ID does not match tested image ID."
    exit 1
fi

echo "PASS: Exact tested image ID verified."

docker image tag "$CI_IMAGE" "$RELEASE_IMAGE"

echo
echo "========== PRESERVE CURRENT PRODUCTION CONTAINER =========="

docker stop shopsphere-api
OLD_STOPPED=1

docker rename shopsphere-api "$OLD_CONTAINER"
OLD_RENAMED=1

echo "Previous production container preserved as $OLD_CONTAINER"

echo
echo "========== START NEW PRODUCTION RELEASE =========="

NEW_CREATED=1

docker run --detach \
    --name shopsphere-api \
    --restart unless-stopped \
    --publish 192.168.150.11:8000:8000 \
    --env-file /etc/shopsphere/production.env \
    --env "SHOPSPHERE_VERSION=$RELEASE_TAG" \
    "$RELEASE_IMAGE"

echo
echo "========== VERIFY NEW RELEASE =========="

ready=0

for attempt in $(seq 1 60); do
    if docker exec \
        -e "EXPECTED_VERSION=$RELEASE_TAG" \
        shopsphere-api \
        python -c '
import json
import os
import urllib.request

expected = os.environ["EXPECTED_VERSION"]

def get(path):
    with urllib.request.urlopen(
        "http://127.0.0.1:8000" + path,
        timeout=4
    ) as response:
        return json.load(response)

health = get("/health")
version = get("/version")
get("/ready")

assert health.get("status") == "healthy", health
assert version.get("version") == expected, version

print("PASS: Health endpoint.")
print("PASS: Database readiness endpoint.")
print("PASS: Expected release version:", expected)
' >/dev/null 2>&1
    then
        ready=1
        break
    fi

    echo "Waiting for production readiness ($attempt/60)..."
    sleep 2
done

if [ "$ready" -ne 1 ]; then
    echo "ERROR: New production release failed verification."
    docker logs --tail 100 shopsphere-api || true
    exit 1
fi

echo
echo "========== DEPLOYMENT SUCCESS =========="

docker inspect shopsphere-api \
    --format 'Container={{.Name}} Image={{.Config.Image}} Status={{.State.Status}}'

echo "Previous container retained: $OLD_CONTAINER"
echo "Previous image retained."
echo "New release: $RELEASE_IMAGE"

REMOTE_SCRIPT
''')
                }
            }
        }
    }

    post {
        always {
            script {
                sh(label: 'Collect logs and clean CI resources', script: '''#!/usr/bin/env bash
set +e

mkdir -p "$CI_ARTIFACT_DIR"

touch \
    "$CI_ARTIFACT_DIR/test-output.log" \
    "$CI_ARTIFACT_DIR/container.log"

if "$CI_DOCKER" container inspect "$CI_CONTAINER" >/dev/null 2>&1; then
    "$CI_DOCKER" logs "$CI_CONTAINER" \
        > "$CI_ARTIFACT_DIR/container.log" 2>&1
fi

"$CI_DOCKER" rm -f "$CI_CONTAINER" >/dev/null 2>&1 || true
"$CI_DOCKER" image rm "$CI_IMAGE" >/dev/null 2>&1 || true
''')

                archiveArtifacts(
                    artifacts: "${env.CI_ARTIFACT_DIR}/**",
                    allowEmptyArchive: true,
                    fingerprint: true
                )
            }
        }
    }
}
