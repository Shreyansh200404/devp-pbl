pipeline {
    agent any

    options {
        timestamps()
        disableConcurrentBuilds()
    }

    environment {
        DOCKERHUB_USER = 'shreyansh200404'
        IMAGE_TAG = "${BUILD_NUMBER}"
        KUBECONFIG = '/var/lib/jenkins/.kube/config'
        K8S_NAMESPACE = 'automated-platform'
    }

    stages {

        // 1. Git Checkout
        stage('Git Checkout') {
            steps {
                checkout scm

                sh '''
                    echo "Repository checkout successful"
                    git log -1 --oneline
                '''
            }
        }

        // 2. Validate Environment
        stage('Validate Environment') {
            steps {
                sh '''
                    set -eu

                    echo "Checking Docker..."
                    docker --version

                    echo "Checking Kubernetes..."
                    kubectl version --client

                    echo "Checking Kubernetes nodes..."
                    kubectl get nodes

                    echo "Checking namespace..."
                    kubectl get namespace "$K8S_NAMESPACE"

                    echo "Environment validation successful"
                '''
            }
        }

        // 3. Python Validation
        stage('Python Validation') {
            steps {
                sh '''
                    set -eu

                    echo "Validating Python services..."

                    python3 -m compileall -q services ops

                    echo "Python validation successful"
                '''
            }
        }

        // 4. Build Docker Images
        stage('Build Docker Images') {
            steps {
                sh '''
                    set -eu

                    echo "Building Microservices image..."

                    docker build \
                        -t "$DOCKERHUB_USER/project12-service:$IMAGE_TAG" \
                        -f services/Dockerfile \
                        ./services

                    echo "Building Gateway image..."

                    docker build \
                        -t "$DOCKERHUB_USER/project12-gateway:$IMAGE_TAG" \
                        -f api-gateway/Dockerfile \
                        .

                    echo "Building Operations image..."

                    docker build \
                        -t "$DOCKERHUB_USER/project12-ops:$IMAGE_TAG" \
                        -f ops/Dockerfile \
                        .

                    echo "All Docker images built successfully"

                    docker images
                '''
            }
        }

        // 5. Push Images to Docker Hub
        stage('Push Images to Docker Hub') {
            steps {
                withCredentials([
                    usernamePassword(
                        credentialsId: 'dockerhub-credentials',
                        usernameVariable: 'DOCKER_USER',
                        passwordVariable: 'DOCKER_PASSWORD'
                    )
                ]) {
                    sh '''
                        set -eu
                        set +x

                        echo "$DOCKER_PASSWORD" | docker login \
                            --username "$DOCKER_USER" \
                            --password-stdin

                        docker push \
                            "$DOCKERHUB_USER/project12-service:$IMAGE_TAG"

                        docker push \
                            "$DOCKERHUB_USER/project12-gateway:$IMAGE_TAG"

                        docker push \
                            "$DOCKERHUB_USER/project12-ops:$IMAGE_TAG"

                        docker logout

                        echo "All images pushed successfully"
                    '''
                }
            }
        }

        // 6. Deploy to Kubernetes
        stage('Deploy to Kubernetes') {
            steps {
                sh '''
                    set -eu

                    deploy_service() {
                        DEPLOYMENT="$1"
                        CONTAINER="$2"
                        IMAGE="$3"

                        echo "-----------------------------------"
                        echo "Deploying: $DEPLOYMENT"
                        echo "Image: $IMAGE"
                        echo "-----------------------------------"

                        kubectl set image \
                            "deployment/$DEPLOYMENT" \
                            "$CONTAINER=$IMAGE" \
                            -n "$K8S_NAMESPACE"

                        kubectl rollout status \
                            "deployment/$DEPLOYMENT" \
                            -n "$K8S_NAMESPACE" \
                            --timeout=300s
                    }

                    # Deploy Python microservices
                    deploy_service auth auth \
                        "$DOCKERHUB_USER/project12-service:$IMAGE_TAG"

                    deploy_service products products \
                        "$DOCKERHUB_USER/project12-service:$IMAGE_TAG"

                    deploy_service orders orders \
                        "$DOCKERHUB_USER/project12-service:$IMAGE_TAG"

                    deploy_service payments payments \
                        "$DOCKERHUB_USER/project12-service:$IMAGE_TAG"

                    deploy_service notifications notifications \
                        "$DOCKERHUB_USER/project12-service:$IMAGE_TAG"

                    # Deploy Operations service
                    deploy_service ops ops \
                        "$DOCKERHUB_USER/project12-ops:$IMAGE_TAG"

                    # Deploy API Gateway
                    deploy_service gateway gateway \
                        "$DOCKERHUB_USER/project12-gateway:$IMAGE_TAG"

                    echo "Kubernetes deployment completed"
                '''
            }
        }

        // 7. Verify Deployment
        stage('Verify Deployment') {
            steps {
                sh '''
                    set -eu

                    echo "Checking deployment status..."

                    kubectl get deployments \
                        -n "$K8S_NAMESPACE"

                    echo "Checking pods..."

                    kubectl get pods \
                        -n "$K8S_NAMESPACE" \
                        -o wide

                    echo "Checking services..."

                    kubectl get services \
                        -n "$K8S_NAMESPACE"

                    echo "Checking rollout status..."

                    for deployment in auth products orders payments notifications ops gateway
                    do
                        kubectl rollout status \
                            "deployment/$deployment" \
                            -n "$K8S_NAMESPACE" \
                            --timeout=60s
                    done

                    echo "All application deployments verified successfully"
                '''
            }
        }
    }

    post {

        success {
            echo '''
            ==========================================
              CI/CD PIPELINE COMPLETED SUCCESSFULLY
            ==========================================
              Git Checkout       : SUCCESS
              Python Validation : SUCCESS
              Docker Build       : SUCCESS
              Docker Hub Push    : SUCCESS
              Kubernetes Deploy : SUCCESS
              Deployment Verify : SUCCESS
            ==========================================
            '''
        }

        failure {
            echo '''
            ==========================================
                    CI/CD PIPELINE FAILED
            ==========================================
            Check Jenkins Console Output.
            Check Kubernetes pod events and logs.
            ==========================================
            '''
        }

        always {
            echo 'Jenkins pipeline execution finished.'
        }
    }
}