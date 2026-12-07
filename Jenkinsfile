pipeline {
    agent any

    options {
        timestamps()
        disableConcurrentBuilds()
        timeout(time: 45, unit: 'MINUTES')
    }

    environment {
        DOCKERHUB_USER = 'shreyansh200404'
        IMAGE_TAG = "build-${BUILD_NUMBER}"
        KUBECONFIG = '/var/lib/jenkins/.kube/config'
        K8S_NAMESPACE = 'automated-platform'
    }

    stages {

        stage('Git Checkout') {
            steps {
                checkout scm
                sh '''
                    set -eu
                    echo "Git checkout successful"
                    git branch --show-current
                    git log -1 --oneline
                '''
            }
        }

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
                '''
            }
        }

        stage('Python Validation') {
            steps {
                sh '''
                    set -eu

                    echo "Validating Python source files..."

                    python3 -m compileall -q services ops

                    echo "Python validation successful"
                '''
            }
        }

        stage('Build Auth Image') {
            steps {
                sh '''
                    set -eu

                    docker build \
                      -t "$DOCKERHUB_USER/project12-auth:$IMAGE_TAG" \
                      -f services/Dockerfile ./services
                '''
            }
        }

        stage('Build Products Image') {
            steps {
                sh '''
                    set -eu

                    docker build \
                      -t "$DOCKERHUB_USER/project12-products:$IMAGE_TAG" \
                      -f services/Dockerfile ./services
                '''
            }
        }

        stage('Build Orders Image') {
            steps {
                sh '''
                    set -eu

                    docker build \
                      -t "$DOCKERHUB_USER/project12-orders:$IMAGE_TAG" \
                      -f services/Dockerfile ./services
                '''
            }
        }

        stage('Build Payments Image') {
            steps {
                sh '''
                    set -eu

                    docker build \
                      -t "$DOCKERHUB_USER/project12-payments:$IMAGE_TAG" \
                      -f services/Dockerfile ./services
                '''
            }
        }

        stage('Build Notifications Image') {
            steps {
                sh '''
                    set -eu

                    docker build \
                      -t "$DOCKERHUB_USER/project12-notifications:$IMAGE_TAG" \
                      -f services/Dockerfile ./services
                '''
            }
        }

        stage('Build Gateway Image') {
            steps {
                sh '''
                    set -eu

                    docker build \
                      -t "$DOCKERHUB_USER/project12-gateway:$IMAGE_TAG" \
                      -f api-gateway/Dockerfile .
                '''
            }
        }

        stage('Build Ops Image') {
            steps {
                sh '''
                    set -eu

                    docker build \
                      -t "$DOCKERHUB_USER/project12-ops:$IMAGE_TAG" \
                      -f ops/Dockerfile .
                '''
            }
        }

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

                        docker push "$DOCKERHUB_USER/project12-auth:$IMAGE_TAG"
                        docker push "$DOCKERHUB_USER/project12-products:$IMAGE_TAG"
                        docker push "$DOCKERHUB_USER/project12-orders:$IMAGE_TAG"
                        docker push "$DOCKERHUB_USER/project12-payments:$IMAGE_TAG"
                        docker push "$DOCKERHUB_USER/project12-notifications:$IMAGE_TAG"
                        docker push "$DOCKERHUB_USER/project12-gateway:$IMAGE_TAG"
                        docker push "$DOCKERHUB_USER/project12-ops:$IMAGE_TAG"

                        docker logout
                    '''
                }
            }
        }

        stage('Deploy to Kubernetes') {
            steps {
                sh '''
                    set -eu

                    echo "Deploying images to Kubernetes..."

                    kubectl set image deployment/auth \
                      auth="$DOCKERHUB_USER/project12-auth:$IMAGE_TAG" \
                      -n "$K8S_NAMESPACE"

                    kubectl set image deployment/products \
                      products="$DOCKERHUB_USER/project12-products:$IMAGE_TAG" \
                      -n "$K8S_NAMESPACE"

                    kubectl set image deployment/orders \
                      orders="$DOCKERHUB_USER/project12-orders:$IMAGE_TAG" \
                      -n "$K8S_NAMESPACE"

                    kubectl set image deployment/payments \
                      payments="$DOCKERHUB_USER/project12-payments:$IMAGE_TAG" \
                      -n "$K8S_NAMESPACE"

                    kubectl set image deployment/notifications \
                      notifications="$DOCKERHUB_USER/project12-notifications:$IMAGE_TAG" \
                      -n "$K8S_NAMESPACE"

                    kubectl set image deployment/gateway \
                      gateway="$DOCKERHUB_USER/project12-gateway:$IMAGE_TAG" \
                      -n "$K8S_NAMESPACE"

                    kubectl set image deployment/ops \
                      ops="$DOCKERHUB_USER/project12-ops:$IMAGE_TAG" \
                      -n "$K8S_NAMESPACE"
                '''
            }
        }

        stage('Verify Kubernetes Deployment') {
            steps {
                sh '''
                    set -eu

                    echo "Waiting for application deployments..."

                    kubectl rollout status deployment/auth \
                      -n "$K8S_NAMESPACE" --timeout=300s

                    kubectl rollout status deployment/products \
                      -n "$K8S_NAMESPACE" --timeout=300s

                    kubectl rollout status deployment/orders \
                      -n "$K8S_NAMESPACE" --timeout=300s

                    kubectl rollout status deployment/payments \
                      -n "$K8S_NAMESPACE" --timeout=300s

                    kubectl rollout status deployment/notifications \
                      -n "$K8S_NAMESPACE" --timeout=300s

                    kubectl rollout status deployment/gateway \
                      -n "$K8S_NAMESPACE" --timeout=300s

                    kubectl rollout status deployment/ops \
                      -n "$K8S_NAMESPACE" --timeout=300s

                    echo "All deployment rollouts completed."

                    kubectl get deployments -n "$K8S_NAMESPACE"
                    kubectl get pods -n "$K8S_NAMESPACE"
                    kubectl get services -n "$K8S_NAMESPACE"
                '''
            }
        }
    }

    post {
        success {
            echo 'SUCCESS: Seven Docker images built, pushed and deployed.'
        }

        failure {
            echo 'FAILED: Check the Jenkins Console Output and Kubernetes events.'
        }

        always {
            echo 'CI/CD pipeline execution completed.'
        }
    }
}